"""Independently replay every native ROI, camera clock, actuator operation and real-model receipt."""

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.signal import correlate

from joint_mount_chd_clamped_microscope import LAYOUT
from joint_mount_chd_field_motion import combined_state
from joint_mount_chd_fractional_audit import counterfactual
from joint_mount_chd_loop_verify import (
    REPLAY_MODEL_DIGEST,
    check,
    installation,
    rate_enrollment,
    receipt,
    verify_field,
)
from joint_mount_chd_middle_verify import verify_run
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_roboflex_trial import (
    CASE,
    INSTALLATION,
    LEADS,
    CatalogMount,
    acceptance,
    clearances,
    installed_mount,
    sources,
)
from joint_mount_chd_route_trial import route_sources, evaluate
from joint_mount_chd_shaft_trace import extract, replay
from joint_mount_chd_shutter_coverage import Excursion, Scene, sensor_counts
from joint_mount_chd_shutter_native import TESTS, sha_image
from joint_mount_chd_shutter_qualification import local_integral
from joint_mount_chd_stage_shutter import stage_matrix


def read(path):
    return json.loads(path.read_bytes())


def coefficient_state(reference, image, delta):
    template = reference[6:-6, 6:-6].astype(float)
    template -= template.mean()

    # Summed-area tables give the centered norm of every 36-pixel patch.
    def area(pixels):
        sums = np.pad(pixels.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return sums[36:, 36:] - sums[36:, :-36] - sums[:-36, 36:] + sums[:-36, :-36]

    denominator = np.sqrt(
        np.maximum(0, area(image**2) - area(image) ** 2 / template.size)
        * (template**2).sum()
    )
    dots = correlate(image, template, mode="valid", method="fft")
    score = np.divide(dots, denominator, out=np.zeros_like(dots), where=denominator > 0)
    peak = score.max()
    y, x = np.where(score >= peak - 0.025)
    offsets = np.column_stack([x, y]) - 6
    inside = np.all(np.abs(offsets) <= 1)
    if np.any(np.abs(offsets) == 6) or np.any(np.abs(offsets + delta) > 6):
        return "unresolved", False
    if peak < 0.90:
        return "unresolved", bool(inside)
    if np.all(np.max(np.abs(offsets), axis=1) > 1):
        return "displaced", False
    return ("within window" if inside else "unresolved"), False


def optical_oracle(reference, image, delta, smooth):
    if np.max(abs(delta)) > 5:
        return "unresolved"
    yy, xx = np.indices(image.shape, dtype=float)
    aligned = map_coordinates(
        image.astype(float),
        [yy + delta[1], xx + delta[0]],
        order=1,
        mode="nearest",
        prefilter=False,
    )
    state, eligible = coefficient_state(reference, aligned, delta)
    if eligible and smooth:
        filtered = [
            gaussian_filter(p.astype(float), 0.55, radius=2, mode="mirror")
            for p in (reference, aligned)
        ]
        confirmed, _ = coefficient_state(*filtered, delta)
        if confirmed == "within window":
            return confirmed
    return state


def verify_segment(folder, req, calibration, previous):
    native = folder / "native"
    data = read(native / "capture.json")
    stored = read(folder / "review.json")
    assert stored == evaluate(folder, req, calibration)
    assert (
        data["period_ms"],
        data["integration_ms"],
        data["field"],
        data["fixture"],
    ) == (10, 5, "bright", req["fixture"])
    scene = Scene(
        "bright",
        live_frames=req["frames"],
        live_dials=req["dials"],
        slip_axis=req["slip_axis"],
        shaft_trace=req.get("shaft_trace"),
    )
    assert (
        data["volume_sha256"] == scene.volume_sha256
        and data["route_sha256"] == scene.route_sha256
    )
    matrix = stage_matrix(calibration, scene.volume_sha256)
    images, positions, states = [], [], []
    peak_average = 0
    worst = Excursion(stored["timing"]["worst_sampled_onset_ms"], 20)
    max_pending = 0
    for i, f in enumerate(data["frames"]):
        assert f["seq"] == previous["seq"] + 1 and f["open_us"] >= previous["close_us"]
        if "id" in previous:
            assert (
                f["gvsp_frame_id"] == previous["id"] % 65535 + 1
                and f["device_timestamp_ns"] > previous["ns"]
            )
        previous.update(
            seq=f["seq"],
            close_us=f["close_us"],
            id=f["gvsp_frame_id"],
            ns=f["device_timestamp_ns"],
        )
        if "sensor_pending" in f:
            assert 1 <= f["sensor_pending"] <= 80 and f["sensor_slot"] == f["slot"]
            assert (
                f["sensor_due_us"]
                == f["due_us"]
                == data["epoch_us"] + 10000 * f["slot"]
            )
            max_pending = max(max_pending, f["sensor_pending"])
            last_ready = i + f["sensor_pending"] - 1
            assert data["frames"][last_ready]["close_us"] <= f["render_end_us"]
            if last_ready + 1 < len(data["frames"]):
                assert data["frames"][last_ready + 1]["close_us"] >= f["trigger_us"]
        assert (
            f["trigger_us"] <= f["receive_us"]
            and f["close_us"] <= f["render_end_us"] <= f["receive_us"]
        )
        a, b = [(f[k] - data["epoch_us"]) / 1000 for k in ("open_us", "close_us")]
        assert b - a >= 5 - 1e-9
        ticks = np.linspace(a, b, 151)
        peak_average = max(
            peak_average, float(np.trapezoid(worst.shift(ticks), ticks) / (b - a))
        )
        predicted = sensor_counts(
            scene.camera, local_integral(scene, a, b, TESTS[req["fixture"]]), f["seed"]
        )
        image = cv2.imread(str(native / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED)
        assert (
            np.array_equal(predicted, image) and sha_image(image) == f["pixel_sha256"]
        )
        pos = matrix @ np.array(
            [
                np.interp((a + b) / 2, scene.times, values)
                for values in scene.poses[:, :2].T
            ]
        )
        images.append(image)
        positions.append(pos)
        if len(images) > 1:
            states.append(
                combined_state(
                    [
                        optical_oracle(
                            images[k],
                            image,
                            pos - positions[k],
                            req.get("spatial_confirmation", False),
                        )
                        for k in (0, len(images) - 2)
                    ]
                )
            )
    assert abs(peak_average - stored["timing"]["worst_sampled_peak_px"]) < 0.001
    assert (
        states == stored["samples"] and combined_state(states) == stored["image_state"]
    )
    assert stored["accepted"] == (
        stored["timing"]["accepted"] and combined_state(states) == "within window"
    )
    return dict(
        primary_index=req["primary_index"],
        knob=req["knob"],
        fixture=req["fixture"],
        accepted=stored["accepted"],
        native_frames=len(images),
        timing=stored["timing"]["accepted"],
        image=stored["image_state"],
        primary_rule_on_native=stored["earlier_axis_check"],
        guaranteed_peak_px=stored["timing"]["guaranteed_peak_px"],
        max_pending=max_pending,
    )


def verify(folder):
    if not __debug__:
        raise ValueError("offline replay requires assertions")
    dest = folder / CASE
    camera = dest / "route-camera"
    meta = read(folder / "installation.json")
    live = read(dest / "result.json")
    assert meta["state"] == "acquired" and meta["model_sha256"] == acceptance.CHECKPOINT
    assert meta["capture"]["files"] == acceptance.capture_files(dest, 2)
    assert all(
        meta[k]["accepted"] for k in ("cable_screen", "preflight", "elastic_preflight")
    )
    cfg = read(camera / "configuration.json")
    calpath = camera / "installed-stage-calibration.json"
    cal = read(calpath)
    dense = "joint_mount_chd_shaft_trace.py" in meta["sources"]
    assert dense == cfg.get("dense", False)
    source_map = sources() | route_sources(
        calpath, pin_native="roi_clock.h" in meta["sources"], dense=dense
    )
    mount_type = CatalogMount
    if "joint_mount_chd_pickup_mount.py" in meta["sources"]:
        from joint_mount_chd_pickup_mount import (
            PickupMount,
            pickup_sources,
            PROPERTIES,
            properties,
        )

        assert (
            acceptance.digest(PROPERTIES.parent / "installed-arm.step")
            == properties()["installed_step_sha256"]
        )
        mount_type = PickupMount
        source_map.update(pickup_sources())
    assert meta["sources"] == {
        k: acceptance.digest(recorded_source(folder, p, k))
        for k, p in source_map.items()
    }
    ids = []
    for t in live["trace"]:
        proof = receipt(t["reply"])
        assert t["result_id"] == proof["result_id"] and proof["resolved_models"] == [
            live["model"]
        ]
        assert (
            datetime.fromisoformat(meta["started_at"])
            <= datetime.fromisoformat(t["reply"]["created_at"])
            <= datetime.fromisoformat(meta["ended_at"])
        )
        ids.append(proof["result_id"])
    assert ids and len(ids) == len(set(ids))
    moves = live["arm_moves"]
    assert all(m["state"] == "completed" and m["lease"] for m in moves)
    rows = read(dest / "field-motion.json")["bursts"]
    ops = read(dest / "step-camera-operations.json")
    bursts = live["motion_bursts"]
    assert len(bursts) == len(rows) == len(ops)
    chosen = [
        i
        for i, b in enumerate(bursts)
        if cfg["scope"] == "all" or b["knob"] in ("stage_x", "stage_y")
    ]
    folders = sorted(
        [p for p in camera.iterdir() if p.is_dir()], key=lambda f: int(f.name)
    )
    assert [f.name for f in folders] == [str(i) for i in range(len(chosen))]
    dials = live["transmission"]["exposure_dials"]
    previous = {"seq": 1, "close_us": 0}
    last_dial = {}
    report = []
    y_count = 0
    for idx, sub in zip(chosen, folders, strict=True):
        b = bursts[idx]
        req = read(sub / "request.json")
        frames = [o["frame"] for o in b["observations"]]
        assert (
            req["primary_index"] == idx
            and req["knob"] == b["knob"]
            and req["frames"] == ops[idx]["result"] == frames
        )
        assert (
            req["operation"] == ops[idx]["operation"] == rows[idx]["operation"]
            and rows[idx]["state"] == "within window"
        )
        assert req["dials"] == {f["frame_id"]: dials[f["frame_id"]] for f in frames}
        assert req.get("spatial_confirmation", False) == cfg.get(
            "spatial_confirmation", False
        )
        y_count += b["knob"] == "stage_y"
        injected = (
            cfg["fixture"] == "y-slip" and b["knob"] == "stage_y" and y_count == 2
        )
        assert req["fixture"] == ("between" if injected else "clean") and req[
            "slip_axis"
        ] == ("stage_y" if b["knob"] == "stage_y" else "stage_x")
        r = verify_segment(sub, req, cal, previous)
        assert bool(r["max_pending"]) == cfg.get("sensor_clock", False)
        assert ("shaft_trace" in req) == dense
        if dense:
            shaft = read(sub / "shaft.json")
            axis = b["knob"]
            if axis in last_dial:
                assert abs(last_dial[axis] - shaft["initial"]["dial"]) <= 1e-10
            last_dial[axis] = shaft["dial_rad"][-1]
            assert (
                shaft["parameters"]
                == live["transmission"]["shafts"]["axes"][b["knob"]]["parameters"]
            )
            replay(shaft)
            trace = extract(shaft, b["observations"], b["knob"])
            assert trace == req["shaft_trace"]
            degrees = np.asarray(trace["dial_deg"])
            times = np.arange(len(degrees)) * trace["step_ms"]
            sparse = np.interp(
                times,
                np.arange(8) * 100,
                [obs["dial_deg"] for obs in b["observations"]],
            )
            error = abs(degrees - sparse)
            r.update(
                dense_samples=len(degrees),
                max_interpolated_error_deg=float(error[times <= 700].max()),
                max_held_tail_error_deg=float(error[times > 700].max()),
            )
        report.append(r)
    done = live["answer"]["outcome"] == "done"
    assert report and all(r["accepted"] for r in report[:-1])
    if done:
        assert report[-1]["accepted"] and moves[-1]["phase"] == "park"
        verify_run(
            folder,
            LEADS,
            mount_type,
            source_map,
            clearances,
            "J1-to-J2 channel",
            rejected_check=clearances,
        )
    else:
        assert (
            not report[-1]["accepted"] and "native route camera hold" in live["fault"]
        )
        assert (
            report[-1]["primary_index"] == len(bursts) - 1
            and moves[-1]["phase"] == "turn " + report[-1]["knob"]
        )
        plan = read(dest / "camera-steps.json")[-1]
        assert (
            plan["knob"] == report[-1]["knob"]
            and plan["steps"][-1]["state"] == "unacknowledged"
        )
    mount = installed_mount(mount_type)
    token = INSTALLATION.set(mount)
    pin = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        manifest, _ = rate_enrollment(CASE)
        task = read(manifest)["cases"][CASE]
        with installation(CASE, task):
            assert verify_field(dest)["released"]
            check(
                CASE,
                root=folder,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=mount.gravity,
            )
        primary = counterfactual(dest, task, live)
        assert primary["max_shifted_rms_dn"] < 1.2
    finally:
        INSTALLATION.reset(token)
        REPLAY_MODEL_DIGEST.reset(pin)
    acceptance.save(
        folder / "route-verification.json",
        dict(
            outcome=live["answer"]["outcome"],
            model=live["model"],
            replies=ids,
            primary_frames=primary["shutters"],
            arm_operations=len(moves),
            native_frames=sum(r["native_frames"] for r in report),
            segments_by_knob=dict(Counter(r["knob"] for r in report)),
            report=report,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    verify(p.parse_args().folder)
