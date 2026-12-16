"""Replay the installed stage motion, arm receipts and commanded-axis optical decision."""

import argparse
from datetime import datetime
import json
from pathlib import Path

import cv2
import numpy as np
from scipy.ndimage import map_coordinates

from bead_volume import SCALE
from joint_mount_chd_clamped_microscope import LAYOUT
from joint_mount_chd_field_motion import combined_state
from joint_mount_chd_field_motion_verify import oracle
from joint_mount_chd_fractional_audit import counterfactual
from joint_mount_chd_loop_verify import (
    REPLAY_MODEL_DIGEST,
    check,
    installation,
    rate_enrollment,
    receipt,
    verify_field,
)
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_roboflex_trial import (
    CASE,
    INSTALLATION,
    LEADS,
    acceptance,
    clearances,
    installed_mount,
    sources,
)
from joint_mount_chd_middle_verify import verify_run
from joint_mount_chd_roboflex_trial import CatalogMount
from joint_mount_chd_shutter_coverage import Scene, sensor_counts
from joint_mount_chd_shutter_native import TESTS, sha_image
from joint_mount_chd_shutter_qualification import local_integral
from joint_mount_chd_stage_shutter import analyze, stage_sources, stage_matrix


def read(path):
    return json.loads(path.read_bytes())


def verify(folder):
    if not __debug__:
        raise ValueError("verification requires Python assertions")
    dest = folder / CASE
    camera = dest / "stage-camera"
    native = camera / "timed-focus"
    meta = read(folder / "installation.json")
    live = read(dest / "result.json")
    if not (camera / "review.json").is_file():
        log = camera / "camera-worker.log"
        detail = log.read_text().strip().splitlines() if log.is_file() else []
        fault = live.get("fault") or "first X segment did not produce a measurement"
        raise ValueError(
            f"stage capture incomplete: {fault}"
            + (f" ({detail[-1]})" if detail else "")
        )
    reviewed = read(camera / "review.json")
    data = read(native / "capture.json")
    req = read(camera / "camera-request.json")
    cal_path = camera / "installed-stage-calibration.json"
    calibration = read(cal_path) if cal_path.exists() else None
    source_map = sources() | stage_sources(
        cal_path if calibration is not None else None
    )
    assert meta["state"] == "acquired" and meta["model_sha256"] == acceptance.CHECKPOINT
    assert meta["sources"] == {
        k: acceptance.digest(recorded_source(folder, p, k))
        for k, p in source_map.items()
    }
    assert meta["capture"]["files"] == acceptance.capture_files(dest, 2)
    assert all(
        meta[k]["accepted"] for k in ("cable_screen", "preflight", "elastic_preflight")
    )
    ids = []
    for t in live["trace"]:
        r = receipt(t["reply"])
        assert t["result_id"] == r["result_id"] and r["resolved_models"] == [
            live["model"]
        ]
        assert (
            datetime.fromisoformat(meta["started_at"])
            <= datetime.fromisoformat(t["reply"]["created_at"])
            <= datetime.fromisoformat(meta["ended_at"])
        )
        ids.append(r["result_id"])
    assert ids and len(ids) == len(set(ids))
    moves = live["arm_moves"]
    assert all(m["lease"] and m["state"] == "completed" for m in moves)
    bursts = live["motion_bursts"]
    stage = next(i for i, b in enumerate(bursts) if b["knob"] == "stage_x")
    frames = [s["frame"] for s in bursts[stage]["observations"]]
    dials = live["transmission"]["exposure_dials"]
    assert frames == req["frames"] and req["dials"] == {
        f["frame_id"]: dials[f["frame_id"]] for f in frames
    }
    primary_row = read(dest / "field-motion.json")["bursts"][stage]
    assert (
        primary_row["state"] == "within window"
        and primary_row["operation"] == reviewed["operation"]
    )
    assert read(dest / "step-camera-operations.json")[stage]["result"] == frames
    assert req["fixture"] == data["fixture"] and (
        data["period_ms"],
        data["integration_ms"],
    ) == (10, 5)
    scene = Scene("bright", live_frames=frames, live_dials=dials)
    assert (
        scene.route_sha256 == data["route_sha256"]
        and scene.volume_sha256 == data["volume_sha256"]
    )
    measured = analyze(native, frames, dials, calibration)
    assert measured == reviewed["result"]
    images, positions = [], []
    yy, xx = np.indices((48, 48), dtype=float)
    independently = []
    for f in data["frames"]:
        a, b = [(f[k] - data["epoch_us"]) / 1000 for k in ("open_us", "close_us")]
        pred = sensor_counts(
            scene.camera, local_integral(scene, a, b, TESTS[data["fixture"]]), f["seed"]
        )
        img = cv2.imread(str(native / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED)
        assert np.array_equal(img, pred) and sha_image(img) == f["pixel_sha256"]
        matrix = (
            -np.diag(SCALE[:2])
            if calibration is None
            else stage_matrix(calibration, scene.volume_sha256)
        )
        pos = matrix @ np.array(
            [np.interp((a + b) / 2, scene.times, v) for v in scene.poses[:, :2].T]
        )
        images.append(img)
        positions.append(pos)
        if len(images) > 1:
            states = []
            for index in (0, len(images) - 2):
                dx, dy = pos - positions[index]
                corrected = map_coordinates(
                    img.astype(float),
                    [yy + dy, xx + dx],
                    order=1,
                    mode="nearest",
                    prefilter=False,
                )
                states.append(oracle(images[index], corrected, "focus"))
            independently.append(combined_state(states))
    assert independently == measured["samples"]
    assert (
        abs(measured["expected_travel_xy_px"][0]) > 0
        and abs(measured["expected_travel_xy_px"][1]) < 0.05
    )
    done = live["answer"]["outcome"] == "done"
    if not measured["accepted"]:
        assert not done and "stage camera hold" in live["fault"]
        assert len(bursts) == stage + 1 and moves[-1]["phase"] == "turn stage_x"
        last = read(dest / "camera-steps.json")[-1]
        assert (
            last["knob"] == "stage_x" and last["steps"][-1]["state"] == "unacknowledged"
        )
    if data["fixture"] == "between":
        assert measured["state"] == "displaced" and not done
    if done:
        assert measured["accepted"]
        verify_run(
            folder,
            LEADS,
            CatalogMount,
            source_map,
            clearances,
            "J1-to-J2 channel",
            rejected_check=clearances,
        )
    mount = installed_mount()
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
        folder / "stage-verification.json",
        dict(
            result=measured,
            model=live["model"],
            replies=ids,
            primary_shutters=primary["shutters"],
            arm_operations=len(moves),
            stage_segment_index=stage,
            outcome=live["answer"]["outcome"],
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    verify(p.parse_args().folder)
