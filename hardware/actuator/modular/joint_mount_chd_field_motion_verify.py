"""Replay camera decisions from native PNGs, actuator receipts and source-volume pixels."""

import argparse
from datetime import datetime
import json
from pathlib import Path

import cv2
import numpy as np

from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_camera_loss import dial_values
from joint_mount_chd_field_motion_trial import extra_sources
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
from joint_mount_chd_roboflex_trial import (
    CASE,
    CatalogMount,
    INSTALLATION,
    LEADS,
    acceptance,
    clearances,
    sources,
)
from joint_mount_chd_clamped_microscope import LAYOUT


def read(path):
    return json.loads(path.read_bytes())


def oracle(reference, image, knob):
    # Direct double-precision Pearson coefficients for every integer translation.
    template = reference[6:-6, 6:-6].astype(float)
    template -= template.mean()
    patches = np.lib.stride_tricks.sliding_window_view(
        image.astype(float), template.shape
    )
    patches = patches - patches.mean(axis=(-2, -1), keepdims=True)
    denom = np.sqrt((patches**2).sum(axis=(-2, -1)) * (template**2).sum())
    scores = np.divide(
        (patches * template).sum(axis=(-2, -1)),
        denom,
        out=np.zeros_like(denom),
        where=denom > 0,
    )
    peak = scores.max()
    y, x = np.where(scores >= peak - 0.025)
    xy = np.column_stack((x, y)) - 6
    relevant = np.abs(
        xy[:, [i for i, axis in enumerate(("stage_x", "stage_y")) if axis != knob]]
    ).max(axis=1)
    if peak < 0.90 or np.any(np.abs(xy) == 6):
        return "unresolved"
    if np.all(relevant > 1):
        return "displaced"
    return "within window" if np.all(relevant <= 1) else "unresolved"


def verify(folder, mode):
    if not __debug__:
        raise ValueError("verification requires Python assertions")
    out = folder / CASE
    capture = read(folder / "installation.json")
    r = read(out / "result.json")
    raw = read(out / "field-motion.json")
    all_sources = sources() | extra_sources()
    assert capture["state"] == "acquired" and all(
        capture[k]["accepted"]
        for k in ("cable_screen", "preflight", "elastic_preflight")
    )
    assert capture["model_sha256"] == acceptance.CHECKPOINT
    assert capture["sources"] == {
        name: acceptance.digest(recorded_source(folder, file, name))
        for name, file in all_sources.items()
    }
    assert capture["capture"]["files"] == acceptance.capture_files(out, 2)
    ids = set()
    for item in r["trace"]:
        rec = receipt(item["reply"])
        uid = rec["result_id"]
        assert (
            uid == item["result_id"]
            and uid not in ids
            and rec["resolved_models"] == [r["model"]]
        )
        assert (
            datetime.fromisoformat(capture["started_at"])
            <= datetime.fromisoformat(item["reply"]["created_at"])
            <= datetime.fromisoformat(capture["ended_at"])
        )
        ids.add(uid)
    assert ids and raw["enforced"] == (mode != "endpoint-only")
    cameras = read(out / "step-camera-operations.json")
    poses = r["transmission"]["exposure_dials"]
    classified = []
    for camera, row, burst in zip(
        cameras, raw["bursts"], r["motion_bursts"], strict=True
    ):
        assert (
            camera["state"] == "completed" and row["operation"] == camera["operation"]
        )
        assert burst["knob"] == row["knob"] and camera["result"] == [
            s["frame"] for s in burst["observations"]
        ]
        frames = camera["result"]
        assert len(frames) == 8
        checks = []
        for i, (f, sample) in enumerate(zip(frames, row["samples"], strict=True)):
            fid = f["frame_id"]
            path = out / "frames" / (fid + ".png")
            assert (
                sample["frame"] == fid
                and f["seq"] == frames[0]["seq"] + i
                and acceptance.digest(path) == f["sha256"]
            )
            image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if i == 0:
                reference = previous = image
                assert sample["state"] == "reference"
                continue
            anchor = oracle(reference, image, row["knob"])
            if "adjacent" in sample:
                adjacent = oracle(previous, image, row["knob"])
                assert (
                    sample["first_state"] == anchor
                    and sample["adjacent"]["state"] == adjacent
                )
                states = {anchor, adjacent}
                checks.append(
                    "displaced"
                    if "displaced" in states
                    else "unresolved"
                    if "unresolved" in states
                    else "within window"
                )
            else:
                checks.append(anchor)
            previous = image
            assert checks[-1] == sample["state"]
        expected = (
            "displaced"
            if "displaced" in checks
            else "unresolved"
            if "unresolved" in checks
            else "within window"
        )
        assert row["state"] == expected
        classified.append(expected)
    manifest, _ = rate_enrollment(CASE)
    task = read(manifest)["cases"][CASE]
    reconstruction = counterfactual(out, task, r)
    assert reconstruction["max_shifted_rms_dn"] < 1.2
    assert all(m["lease"] and m["state"] == "completed" for m in r["arm_moves"])
    plans = read(out / "camera-steps.json")
    if mode == "healthy":
        assert not raw["injection"] and set(classified) == {"within window"}
    else:
        assert classified[0] == "displaced" and all(
            v == "within window" for v in classified[1:]
        )
        first = cameras[0]["result"]
        pulse = raw["injection"]["samples"]
        assert [v["sequence"] for v in pulse] == [f["seq"] for f in first]
        actuals = [poses[f["frame_id"]]["stage_x"] for f in first]
        np.testing.assert_allclose(actuals, [0, 0, 12, 12, 12, 0, 0, 0], atol=1e-7)
        np.testing.assert_allclose(actuals, [v["stage_x_deg"] for v in pulse])
        assert [
            s.get("first_state", s["state"]) for s in raw["bursts"][0]["samples"]
        ] == [
            "reference",
            "within window",
            "displaced",
            "displaced",
            "displaced",
            "within window",
            "within window",
            "within window",
        ]
        assert dial_values(plans[0]["before_dials"])["stage_x"] == 0
    if mode == "excursion":
        assert not r["passed"] and r["answer"]["outcome"] == "unresolved"
        assert [m["phase"] for m in r["arm_moves"]] == [
            "park",
            "index focus",
            "insert focus",
            "turn focus",
        ]
        assert len(plans) == len(classified) == len(plans[0]["steps"]) == 1
        assert (
            plans[0]["steps"][0]["state"] == "unacknowledged"
            and "lateral specimen motion displaced" in r["fault"]
        )
        report = read(out / "executed-turn-readback.json")
        assert report["readback_complete"] and report["dials"]["stage_x"] == 0
        assert abs(report["dials"]["focus"] - plans[0]["steps"][0]["target_deg"]) <= 2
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
            with installation(CASE, task):
                assert verify_field(out)["released"]
                check(
                    CASE,
                    root=folder,
                    layout_path=LAYOUT,
                    fixed_route=False,
                    gravity_m_s2=mount.gravity,
                )
        finally:
            REPLAY_MODEL_DIGEST.reset(pin)
            INSTALLATION.reset(token)
    else:
        assert (
            r["passed"]
            and r["answer"]["outcome"] == "done"
            and r["arm_moves"][-1]["phase"] == "park"
        )
        if mode == "endpoint-only":
            assert plans[0]["steps"][0]["state"] == "acknowledged"
            assert dial_values(plans[0]["steps"][0]["dials"])["stage_x"] == 0
        verify_run(
            folder,
            LEADS,
            CatalogMount,
            all_sources,
            clearances,
            "J1-to-J2 channel",
            rejected_check=clearances,
        )
    acceptance.save(
        folder / "optical-verification.json",
        dict(
            mode=mode,
            checkpoint=capture["model_sha256"],
            replies=len(ids),
            reply_ids=sorted(ids),
            outcome=r["answer"]["outcome"],
            bursts=len(classified),
            failed_bursts=classified.count("displaced"),
            leased_operations=len(r["arm_moves"]),
            final_phase=r["arm_moves"][-1]["phase"],
            reconstruction=reconstruction,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--mode", required=True, choices=("healthy", "endpoint-only", "excursion")
    )
    args = parser.parse_args()
    verify(args.folder.resolve(), args.mode)
