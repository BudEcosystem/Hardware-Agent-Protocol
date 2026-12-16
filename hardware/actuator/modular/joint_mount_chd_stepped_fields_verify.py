"""Replay the mounted specimen pair and compare the stage-slip stop points."""

import argparse
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.optimize import minimize_scalar
from joint_mount_chd_stepped_fields import CASES, HERE, OUT, InclinedMount, acceptance
from joint_mount_chd_passive_dial_trial import CASE, PRIOR
from joint_mount_chd_fractional_trial import installation
from joint_mount_chd_fractional_audit import counterfactual, verify_index
from joint_mount_chd_parked_audit import verify as verify_field
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_reference_audit import rate_enrollment, transport
from joint_mount_chd_workcell_mount_verify import (
    read,
    verify_steps,
    verify as verify_mount,
)
from joint_mount_chd_site_enrollment import REPLAY_MODEL_DIGEST
from joint_mount_chd_mount_cone import LAYOUT
from joint_mount_chd_camera_loss import dial_values, AXES, DIAL_WINDOW_DEG
from joint_mount_chd_force_live import MODEL
from bead_volume import BeadCamera
from ollama_decision import receipt
from rack_bead_focus import exposure_limit_evidence, MIN_PEAK_DN


def replay(out, name, capture, meta, ids):
    folder = out / name
    assert capture["files"] == acceptance.capture_files(folder, 2)
    path, pin = rate_enrollment(name)
    assert capture["enrollment"] == pin
    task = read(path)["cases"][name]
    r = read(folder / "result.json")
    prof = read(folder / "site-profile.json")
    assert (
        prof["result_sha256"] == acceptance.digest(folder / "result.json")
        and prof["checkpoint"] == acceptance.CHECKPOINT
    )
    assert r["model"] == MODEL and r["trace"]
    start, end = map(datetime.fromisoformat, [meta["started_at"], meta["ended_at"]])
    for t in r["trace"]:
        identity = receipt(t["reply"])
        assert (
            identity["result_id"] == t["result_id"]
            and t["result_id"] not in ids
            and identity["resolved_models"] == [MODEL]
        )
        assert start <= datetime.fromisoformat(t["reply"]["created_at"]) <= end
        ids.add(t["result_id"])
    with installation(name, task) as alias:
        assert alias == r["transmission"]["field"]
        gate = verify_field(folder)
        _, segs = transport(folder)
        if r["arm_moves"]:
            assert (
                gate["released"]
                and segs
                and all(
                    m["state"] == "completed" and m["lease"] for m in r["arm_moves"]
                )
            )
            check(
                name,
                root=out,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=InclinedMount(2, 170).gravity,
                drive_duty=True,
                per_operation_duty=True,
            )
        else:
            assert not gate["released"] and not segs
        shutter = counterfactual(folder, task, r)
        proof = None
        if r["answer"]["outcome"] == "exposure_limited":
            bursts = [c["result"] for c in r["calls"] if c["name"] == "stream_frames"]
            proof = exposure_limit_evidence(
                SimpleNamespace(
                    camera_model=BeadCamera(field=alias),
                    recorded_frame_angles=r["transmission"]["exposure_dials"],
                ),
                bursts,
                r["answer"]["max_gain_projections"],
            )
            assert (
                proof == r["exposure_limit_evidence"]
                and proof["sufficient"]
                and proof["source_signal_ceiling_dn"] + 5 < MIN_PEAK_DN
            )
    assert (
        shutter["max_shifted_rms_dn"] < 1.2
        and shutter["nominal_rms_dn"] > shutter["shifted_rms_dn"]
    )
    return r, dict(
        field=task["installed_field"],
        requested_field=task["field"],
        released=gate["released"],
        outcome=r["answer"]["outcome"],
        fault=r["fault"],
        frames=shutter["shutters"],
        moving_frames=gate["moving_exposures"],
        operations=len(r["arm_moves"]),
        replies=len(r["trace"]),
        last_phase=r["arm_moves"][-1]["phase"] if r["arm_moves"] else None,
        terminal_dials=r["final_dials"],
        max_image_reconstruction_rms_dn=shutter["max_shifted_rms_dn"],
        exposure_limit=proof,
    )


def passive_motion(folder):
    return max(
        abs(dial_values(step["dials"])[axis] - dial_values(plan["before_dials"])[axis])
        for plan in read(folder / "camera-steps.json")
        for step in plan["steps"]
        for axis in AXES
        if axis != plan["knob"]
    )


def verify_fields(out, ids, *, guarded):
    meta = read(out / "run.json")
    assert (
        meta["status"] == "complete"
        and meta["requested"] == list(CASES)
        and set(meta["cases"]) == set(CASES)
    )
    assert meta["model_digest"] == acceptance.CHECKPOINT
    archived = HERE / "joint_mount_chd_camera_steps.py" if guarded else PRIOR
    assert meta["sources"]["joint_mount_chd_camera_steps.py"] == acceptance.digest(
        archived
    )
    for name, h in meta["sources"].items():
        src = Path(acceptance.__file__) if name == "acceptance.py" else HERE / name
        assert h == acceptance.digest(src) or (
            name == "joint_mount_chd_camera_steps.py" and h == acceptance.digest(PRIOR)
        )
    rows = {}
    for name in CASES:
        cap = meta["cases"][name]
        assert (cap["mount"]["inclination_deg"], cap["mount"]["azimuth_deg"]) == (
            2,
            170,
        )
        r, row = replay(out, name, cap, meta, ids)
        row["actions"] = [t.get("action") for t in r["trace"] if t.get("action")]
        if name == "indexed-offset-dim":
            assert (
                row["released"]
                and r["passed"]
                and row["outcome"] == "exposure_limited"
                and row["last_phase"] == "turn light"
            )
            info = verify_steps(out / name, r, require_anchor=True)
            row.update(info)
            task = read(rate_enrollment(name)[0])["cases"][name]
            row["lattice"] = verify_index(out / name, r, task)
            row["position_error_um"] = r["specimen_check"]["error_um"]
            row["peak_static_nm"] = cap["mount"]["peak"]["nm"]
            assert row["peak_static_nm"] <= 14
            row["max_unselected_displacement_deg"] = passive_motion(out / name)
            assert row["max_unselected_displacement_deg"] <= DIAL_WINDOW_DEG
        else:
            assert (
                not row["released"]
                and row["outcome"] == "unresolved"
                and not row["operations"]
                and not any(r["final_dials"].values())
            )
        rows[name] = row
    return rows


def verify_slip(out, ids, baseline):
    meta = read(out / "run.json")
    assert (
        meta["baseline"] is baseline
        and meta["state"] == "acquired"
        and meta["checkpoint"] == acceptance.CHECKPOINT
    )
    assert meta["fixture_sha256"] == acceptance.digest(
        HERE / "joint_mount_chd_passive_dial_trial.py"
    )
    assert meta["controller_sha256"] == acceptance.digest(
        PRIOR if baseline else HERE / "joint_mount_chd_camera_steps.py"
    )
    r, row = replay(out, CASE, meta["capture"], meta, ids)
    folder = out / CASE
    inject = read(folder / "stage-slip.json")
    assert (
        inject["knob"] == "focus"
        and inject["sample"] > 0
        and inject["before"]["stage_x"] == 0
        and inject["after"]["stage_x"] == 0.8
    )
    assert all(
        inject["before"][k] == inject["after"][k] for k in AXES if k != "stage_x"
    )
    (plan,) = read(folder / "camera-steps.json")
    (command,) = [c for c in r["calls"] if c["name"] == "turn_knob"]
    assert command["result"]["error"] == r["fault"] and command["args"] == dict(
        knob="focus", target_deg=-60
    )
    assert (
        not r["passed"]
        and row["outcome"] == "unresolved"
        and r["final_dials"]["stage_x"] == 0.8
    )
    expected_steps = 8 if baseline else 1
    assert (
        len(plan["steps"]) == expected_steps
        and len(r["motion_bursts"]) == expected_steps
    )
    assert [op["phase"] for op in r["arm_moves"]] == [
        "park",
        "index focus",
        "insert focus",
    ] + ["turn focus"] * expected_steps
    assert [step["state"] for step in plan["steps"]] == (
        ["acknowledged"] * 8 if baseline else ["unacknowledged"]
    )
    assert (
        "an unselected dial moved" if baseline else "unselected stage_x dial moved"
    ) in r["fault"]
    poses = r["transmission"]["exposure_dials"]
    turns = r["arm_moves"][3:]
    for step, burst, turn in zip(plan["steps"], r["motion_bursts"], turns, strict=True):
        assert (
            abs(turn["target"][-1] - step["target_deg"]) <= 360 / 65536
            and abs(dial_values(step["dials"])["focus"] - step["target_deg"]) <= 2
        )
        assert dial_values(step["dials"])["stage_x"] == 0.8
        for shot in burst["observations"]:
            frame = shot["frame"]
            assert (
                frame["seq"] > inject["sequence"]
                and poses[frame["frame_id"]]["stage_x"] == 0.8
            )
    # Fit a common X displacement to the eight raw images of the first stroke.
    # Other axes retain their shutter-time values. Exclude X readback from the fit.
    shots = [x["frame"]["frame_id"] for x in r["motion_bursts"][0]["observations"]]
    task = read(rate_enrollment(CASE)[0])["cases"][CASE]

    def optical_error(angle):
        candidate = {fid: dict(poses[fid], stage_x=angle) for fid in shots}
        return counterfactual(
            folder, task, {"transmission": {"exposure_dials": candidate}}
        )["shifted_rms_dn"]

    fit = minimize_scalar(
        optical_error, bounds=(-2, 2), method="bounded", options={"xatol": 1e-5}
    )
    assert fit.success
    row["first_burst_x_fit"] = dict(
        frames=len(shots),
        estimated_deg=float(fit.x),
        rms_dn=float(fit.fun),
        stationary_x_rms_dn=optical_error(0),
        measured_x_rms_dn=optical_error(0.8),
    )
    optical = row["first_burst_x_fit"]
    assert abs(optical["estimated_deg"] - inject["after"]["stage_x"]) <= DIAL_WINDOW_DEG
    assert optical["measured_x_rms_dn"] < 1.2 < optical["stationary_x_rms_dn"]
    report = read(folder / "executed-turn-readback.json")
    assert (
        report["readback_complete"]
        and report["dials"] == r["final_dials"]
        and report["final_arm_operation"] == turns[-1]
    )
    focus_duty = [
        op
        for op in read(out / "drive-duty.json")["operations"]
        if op["phase"] == "turn focus"
    ]
    assert [op["operation"] for op in focus_duty] == [
        turn["operation_id"] for turn in turns
    ]
    row.update(
        focus_trajectory_seconds=sum(op["duration_s"] for op in focus_duty),
        focus_j1_squared_torque_integral_nm2_s=sum(
            op["integral_nm2_s"][0] for op in focus_duty
        ),
        applied_stage_x_deg=0.8,
        focus_target_at_detection_deg=plan["steps"][-1]["target_deg"],
        focus_steps_issued=expected_steps,
        reconciled_terminal_frame=report["frames"][-1]["frame_id"],
    )
    return row


def verify_closeout(out, ids):
    from joint_mount_chd_exposure_park import FIELD
    from joint_mount_chd_recovery_verify import holding
    from joint_mount_chd_mount_cone import CandidateLayout
    from joint_mount_chd_refusal_state import endpoint_summary, ENCODER_COUNT_DEG
    from pickup_rack import radial

    meta = read(out / "run.json")
    assert (
        meta["case"] == FIELD
        and meta["state"] == "acquired"
        and meta["model_digest"] == acceptance.CHECKPOINT
    )
    controller = out / "controllers/joint_mount_chd_exposure_park.py"
    if not controller.is_file():
        controller = HERE / "joint_mount_chd_exposure_park.py"
    assert meta["controller_sha256"] == acceptance.digest(controller)
    assert meta["step_sha256"] == acceptance.digest(
        HERE / "joint_mount_chd_camera_steps.py"
    )
    r, row = replay(out, FIELD, meta["capture"], meta, ids)
    assert r["passed"] and row["outcome"] == "exposure_limited" and not r["fault"]
    folder = out / FIELD
    row.update(verify_steps(folder, r, require_anchor=True))
    rec = read(folder / "exposure-park.json")
    ops = r["arm_moves"]
    assert (
        rec["state"] == "parked"
        and rec["science_outcome"] == row["outcome"]
        and rec["submitted_frame"] == r["answer"]["frame_id"]
    )
    assert (
        rec["gain_bounds"] == r["answer"]["max_gain_projections"]
        and row["exposure_limit"]["sufficient"]
    )
    assert (
        ops[-3]["phase"] == "turn light"
        and ops[-3]["operation_id"] == rec["last_science_operation"]
    )
    assert rec["operations"] == ops[-2:] and [x["phase"] for x in ops[-2:]] == [
        "withdraw light",
        "park",
    ]
    original, held, clear, parked, final = rec["observations"]
    for prev, now in zip(rec["observations"], rec["observations"][1:]):
        assert (
            endpoint_summary(prev["joints"], now["joints"])["net_arm_endpoint"]
            != "insufficient_evidence"
        )
        assert (
            now["dials"]["epoch"] == prev["dials"]["epoch"]
            and now["dials"]["sequence"] > prev["dials"]["sequence"]
        )
        assert (
            dial_values(now["dials"])
            == dial_values(original["dials"])
            == r["final_dials"]
        )
    for obs, op in zip((held, clear, parked), ops[-3:], strict=True):
        np.testing.assert_allclose(
            obs["joints"]["value"], op["target"], atol=0.02, rtol=0
        )
    assert (
        abs(clear["joints"]["value"][-1] - held["joints"]["value"][-1])
        <= ENCODER_COUNT_DEG
    )
    layout = CandidateLayout.read(LAYOUT)
    delta = (
        layout.frames(held["joints"]["value"])[1][:3, 3]
        - layout.frames(clear["joints"]["value"])[1][:3, 3]
    )
    direction = radial(r["station_angles_deg"]["light"])
    axial = float(delta @ direction)
    assert (
        abs(axial - 25) < 0.1 and np.linalg.norm(delta - axial * direction) < 0.1
    )
    row["withdrawal_mm"] = axial
    row["transverse_mm"] = float(np.linalg.norm(delta - axial * direction))
    row["seated_holding"] = holding(r, original, held)
    row["parked_holding"] = holding(r, parked, final)
    duty = read(out / "drive-duty.json")["operations"][-2:]
    assert [entry["operation"] for entry in duty] == [
        x["operation_id"] for x in ops[-2:]
    ]
    seconds = sum(entry["duration_s"] for entry in duty)
    move = np.sum([entry["integral_nm2_s"] for entry in duty], axis=0)
    stay = 600 * np.square(row["seated_holding"]["nominal_gravity_nm"])
    leave = move + (600 - seconds) * np.square(
        row["parked_holding"]["nominal_gravity_nm"]
    )
    row.update(
        closeout_time_s=seconds,
        stay_600s_nm2_s=stay.tolist(),
        park_600s_nm2_s=leave.tolist(),
    )
    return row


def verify(out):
    ids = set()
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        rows = {
            "baseline_fields": verify_fields(out, ids, guarded=False),
            "guarded_fields": verify_fields(out / "guarded-fields", ids, guarded=True),
        }
        for label, baseline in [
            ("previous-controller", True),
            ("current-controller", False),
        ]:
            rows[label] = verify_slip(out / label, ids, baseline)
        bright = out / "guarded-bright"
        install = read(bright / "installation.json")
        assert install["source_sha256"][
            "joint_mount_chd_camera_steps.py"
        ] == acceptance.digest(HERE / "joint_mount_chd_camera_steps.py")
        normal = verify_mount(bright)
        assert normal["outcome"] == "done" and normal["last_phase"] == "park"
        for attempt in read(bright / CASE / "result.json")["trace"]:
            assert attempt["result_id"] not in ids
            ids.add(attempt["result_id"])
        normal["max_unselected_displacement_deg"] = passive_motion(bright / CASE)
        assert normal["max_unselected_displacement_deg"] <= DIAL_WINDOW_DEG
        rows["guarded_bright"] = normal
        rows["park_after_limit"] = verify_closeout(out / "park-after-limit", ids)
        return dict(**rows, unique_model_replies=len(ids))
    finally:
        REPLAY_MODEL_DIGEST.reset(token)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, default=OUT, nargs="?")
    path = p.parse_args().output
    acceptance.save(path / "verification.json", verify(path))
