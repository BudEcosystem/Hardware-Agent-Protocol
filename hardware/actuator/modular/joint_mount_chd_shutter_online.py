"""Check the first focus adjustment on a second, timed camera before issuing the next wrist segment."""

import argparse
import asyncio
from functools import partial
import json
from pathlib import Path

import cv2
from joint_mount_chd_shutter_worker import collect
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_middle_verify import verify_run
from joint_mount_chd_roboflex_trial import LEADS, clearances
from joint_mount_chd_field_motion_trial import FieldMotionInspection, extra_sources
from joint_mount_chd_field_motion import combined_state
from joint_mount_chd_roboflex_trial import (
    CASE,
    CatalogMount,
    INSTALLATION,
    acquire,
    acceptance,
    sources,
)
from joint_mount_chd_shutter_coverage import OUT, Scene, ShutterTable, frame_state
from joint_mount_chd_shutter_native import TESTS, sha_image
from joint_mount_chd_loop_verify import (
    REPLAY_MODEL_DIGEST,
    check,
    installation,
    rate_enrollment,
    receipt,
    verify_field,
)
from joint_mount_chd_clamped_microscope import LAYOUT
from joint_mount_chd_fractional_audit import counterfactual


def pinned(worker=True):
    assets = {
        p.name: p
        for p in [
            Path(__file__),
            Path(__file__).with_name("joint_mount_chd_shutter_coverage.py"),
            Path(__file__).with_name("joint_mount_chd_shutter_native.py"),
            Path(__file__).parent / "workcell/gige_transport.py",
            OUT / "qualification.json",
        ]
    }
    if worker:
        assets["joint_mount_chd_shutter_worker.py"] = Path(__file__).with_name(
            "joint_mount_chd_shutter_worker.py"
        )
    return extra_sources() | assets


def qualification():
    return next(
        r
        for r in json.loads((OUT / "qualification.json").read_bytes())
        if (r["mode"], r["field"], r["period_ms"], r["integration_ms"])
        == ("native-buffered", "bright", 10, 5)
    )


def assess(folder, profile):
    sample = json.loads((folder / "capture.json").read_bytes())
    frames = sample["frames"]
    if not frames:
        raise ValueError("missing timed camera frames")
    end = sample["epoch_us"]
    gaps = []
    states = []
    previous = None
    for i, f in enumerate(frames):
        gaps.append(max(0, f["open_us"] - end) / 1000)
        if (
            f["pfnc"] != 0x01100005
            or f["exposure_readback_us"] != 5000
            or f["device_serial"] != "HMSbead01"
            or f["close_us"] - f["open_us"] < 5000
            or f["open_us"] < end
            or f["receive_us"] < f["close_us"]
        ):
            raise ValueError("invalid timed shutter receipt")
        end = f["close_us"]
        image = cv2.imread(str(folder / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED)
        if sha_image(image) != f["pixel_sha256"]:
            raise ValueError("timed camera payload mismatch")
        if i == 0:
            reference = image
        else:
            if (
                f["gvsp_frame_id"] != frames[i - 1]["gvsp_frame_id"] % 65535 + 1
                or f["device_timestamp_ns"] <= frames[i - 1]["device_timestamp_ns"]
            ):
                raise ValueError("timed camera sequence discontinuity")
            states.append(frame_state(reference, previous, image))
        previous = image
    gaps.append(max(0, sample["epoch_us"] + 800000 - end) / 1000)
    image_status = combined_state(states)
    all_slots = [r["slot"] for r in frames] == list(range(80))
    cadence_ok = all_slots and max(gaps) <= profile["longest_blind_interval_ms"]
    return dict(
        image_status=image_status,
        cadence_within_enrollment=cadence_ok,
        complete_slots=all_slots,
        frames=len(frames),
        largest_gap_ms=max(gaps),
        accepted=profile["meets_20ms_screen"]
        and cadence_ok
        and image_status == "within window",
    )


class TimedFirstFocus(FieldMotionInspection):
    def __init__(self, operator, *, executable, fixture, **kwargs):
        super().__init__(operator, **kwargs)
        self.executable = executable
        self.fixture = fixture
        self.measured = False

    async def observed_drive(self, knob, target):
        burst = await super().observed_drive(knob, target)
        if self.measured:
            return burst
        if knob != "focus":
            raise ValueError("enrolled first adjustment must be focus")
        self.measured = True
        source = self.rig.motion_frames[-1]["observations"]
        frames = [s["frame"] for s in source]
        if (frames[0]["frame_id"], frames[-1]["frame_id"]) != (
            burst["first_frame"],
            burst["last_frame"],
        ):
            raise ValueError(
                "live focus trace does not match the acknowledged arm segment"
            )
        folder = self.folder / "timed-focus"
        await collect(
            self.executable,
            self.folder,
            self.fixture,
            frames,
            self.rig.recorded_frame_angles,
        )
        result = assess(folder, qualification())
        acceptance.save(
            self.folder / "timed-focus-review.json",
            dict(
                acquisition_process="camera worker",
                result=result,
                executable_sha256=acceptance.digest(self.executable),
                source_frames=[f["frame_id"] for f in frames],
                optical_operation=self.rows[-1]["operation"],
            ),
        )
        if not result["accepted"]:
            raise ValueError(
                f"timed focus hold: {result['image_status']}, coverage {result['cadence_within_enrollment']}"
            )
        return burst


def verify(folder):
    if not __debug__:
        raise ValueError("verification requires Python assertions")
    dest = folder / CASE
    meta = json.loads((folder / "installation.json").read_bytes())
    live = json.loads((dest / "result.json").read_bytes())
    review = json.loads((dest / "timed-focus-review.json").read_bytes())
    assert meta["state"] == "acquired" and meta["model_sha256"] == acceptance.CHECKPOINT
    source_map = sources() | pinned(worker="acquisition_process" in review)
    assert meta["sources"] == {
        n: acceptance.digest(recorded_source(folder, p, n))
        for n, p in source_map.items()
    }
    assert meta["capture"]["files"] == acceptance.capture_files(dest, 2)
    assert all(
        meta[k]["accepted"] for k in ("cable_screen", "preflight", "elastic_preflight")
    )
    ids = [receipt(t["reply"])["result_id"] for t in live["trace"]]
    assert (
        ids
        and len(set(ids)) == len(ids)
        and ids == [t["result_id"] for t in live["trace"]]
    )
    assert all(
        receipt(t["reply"])["resolved_models"] == [live["model"]] for t in live["trace"]
    )
    done = live["answer"]["outcome"] == "done"
    if not done:
        assert (
            live["answer"]["outcome"] == "unresolved"
            and "timed focus hold" in live["fault"]
        )
        assert [m["phase"] for m in live["arm_moves"]] == [
            "park",
            "index focus",
            "insert focus",
            "turn focus",
        ]
        (plan,) = json.loads((dest / "camera-steps.json").read_bytes())
        assert len(plan["steps"]) == 1 and plan["steps"][0]["state"] == "unacknowledged"
        state = json.loads((dest / "executed-turn-readback.json").read_bytes())
        assert state["readback_complete"] and state["dials"]["stage_x"] == 0
    assert all(m["lease"] and m["state"] == "completed" for m in live["arm_moves"])
    section = json.loads((dest / "field-motion.json").read_bytes())["bursts"]
    assert (
        section[0]["state"] == "within window"
        and section[0]["operation"] == review["optical_operation"]
    )
    burst = live["motion_bursts"][0]
    frames = [s["frame"] for s in burst["observations"]]
    assert review["source_frames"] == [f["frame_id"] for f in frames]
    scene = Scene(
        "bright", live_frames=frames, live_dials=live["transmission"]["exposure_dials"]
    )
    capdir = dest / "timed-focus"
    data = json.loads((capdir / "capture.json").read_bytes())
    assert (
        data["route_sha256"] == scene.route_sha256
        and data["volume_sha256"] == scene.volume_sha256
    )
    assert data["fixture"] in ("clean", "between") and (
        data["period_ms"],
        data["integration_ms"],
    ) == (10, 5)
    table = ShutterTable(scene, TESTS[data["fixture"]])
    for f in data["frames"]:
        a, b = [(f[k] - data["epoch_us"]) / 1000 for k in ("open_us", "close_us")]
        assert f["pixel_sha256"] == sha_image(table.exposure(a, b, f["seed"]))
    result = assess(capdir, qualification())
    assert result == review["result"] and result["accepted"] == done
    if data["fixture"] == "between":
        assert result["image_status"] == "displaced" and not done
    if done:
        verify_run(
            folder,
            LEADS,
            CatalogMount,
            source_map,
            clearances,
            "J1-to-J2 channel",
            rejected_check=clearances,
        )
    mount = CatalogMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35,
    )
    token = INSTALLATION.set(mount)
    pin = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        manifest, _ = rate_enrollment(CASE)
        task = json.loads(manifest.read_bytes())["cases"][CASE]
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
        folder / "timed-verification.json",
        dict(
            model=live["model"],
            replies=ids,
            native=result,
            primary=primary,
            arm_operations=len(live["arm_moves"]),
            outcome=live["answer"]["outcome"],
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("acquire", "verify"))
    p.add_argument("folder", type=Path)
    p.add_argument("--executable", type=Path)
    p.add_argument("--fixture", choices=("clean", "between"), default="between")
    a = p.parse_args()
    if a.action == "acquire":
        if not a.executable:
            p.error("the native ROI fixture is required")
        if not qualification()["meets_20ms_screen"]:
            raise ValueError("tested bright-field timing is unqualified")
        asyncio.run(
            acquire(
                a.folder,
                1,
                inspection_type=partial(
                    TimedFirstFocus, fixture=a.fixture, executable=a.executable
                ),
                extra_sources=pinned(),
            )
        )
    verify(a.folder)
