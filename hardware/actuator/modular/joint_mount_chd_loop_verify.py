"""Rebuild both mechanical scenes, replay the arm and verify recorded-volume microscopy."""

import argparse
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import mujoco
import numpy as np
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_harness_microscope import (
    CASE,
    INSTALLATION,
    LAYOUT,
    OUT,
    SOURCES,
    DressedMount,
    WiredLayout,
    acceptance,
)
from joint_mount_chd_loop_microscope import ElasticMount
from joint_mount_chd_loop_precision import free_tip, guide_comparison
from joint_mount_chd_loop_budget import LoopBudget
from joint_mount_chd_layout import CandidateLayout
from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_trial import candidate_scene, foundation_matrices
from joint_mount_chd_workcell_mount_verify import read, verify_steps
from joint_mount_chd_stepped_fields_verify import passive_motion
from joint_mount_chd_camera_loss import DIAL_WINDOW_DEG
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_refusal_state import terminal_state
from joint_mount_chd_reference_audit import rate_enrollment
from joint_mount_chd_fractional_trial import installation
from joint_mount_chd_parked_audit import verify as verify_field
from joint_mount_chd_fractional_audit import counterfactual, verify_index
from joint_mount_chd_site_enrollment import REPLAY_MODEL_DIGEST
from ollama_decision import receipt

CASES = {"bright": 0.0, "rate-100": 1.0, "rate-120": 1.2, "rate-120-adjusted": 1.2}


def native_witness(model, pose, depth):
    d = mujoco.MjData(model)
    d.qpos[:] = np.radians(pose)
    mujoco.mj_forward(model, d)
    d.qacc[:] = 0
    mujoco.mj_inverse(model, d)
    bias = d.qfrc_inverse.copy()
    np.testing.assert_allclose(bias, d.qfrc_bias - d.qfrc_spring, atol=1e-10, rtol=0)
    tcp = d.site("tcp")
    point = tcp.xpos + depth * 0.001 * tcp.xmat.reshape(3, 3)[:, 2]
    jac = np.empty((3, 4))
    mujoco.mj_jac(model, d, jac, None, point, model.body("flange").id)
    lever = np.linalg.norm(jac, axis=0)
    return np.abs(bias) + 10 * lever, np.abs(d.qfrc_bias) + 10 * lever


def alternative_pose(layout, model):
    from twin import Twin, CLEARANCE_M

    plain = Twin(layout)
    pose = [-55.0, 0.0, 0.0, 0.0]
    data = mujoco.MjData(model)
    data.qpos[:] = np.radians(pose)
    mujoco.mj_forward(model, data)
    gap = plain.clearance(plain.state(pose))
    fixture_ids = [
        i
        for i in range(model.ngeom)
        if model.geom(i).name.startswith("guide-")
        or model.geom(i).name.endswith(("-post", "-arbor"))
    ]
    moving = [
        i for i in range(model.ngeom) if model.geom(i).name.startswith(("m", "tool-"))
    ]
    fixture_gap = min(
        mujoco.mj_geomDistance(model, data, a, b, 0.10, None)
        for a in moving
        for b in fixture_ids
    )
    assert min(gap, fixture_gap) >= CLEARANCE_M
    applied, bare = native_witness(model, pose, 50)
    neutral = model.qpos_spring[0]
    try:
        model.qpos_spring[0] = 0
        zero_neutral = native_witness(model, pose, 50)[0][0]
    finally:
        model.qpos_spring[0] = neutral
    return dict(
        pose_deg=pose,
        contact_mm=50,
        arm_gap_mm=1000 * gap,
        fixture_gap_mm=1000 * fixture_gap,
        mass_only_nm=bare[0],
        zero_neutral_nm=zero_neutral,
        adjusted_nm=applied[0],
    )


def verify_case(out, name, rate):
    path = out / name
    spec = read(path / "installation.json")
    folder = path / CASE
    if spec.get("state") != "acquired":
        raise ValueError(
            f"Work order {name} is {spec.get('state')}, expected an acquired record"
        )
    cap = spec["capture"]
    assert cap["files"] == acceptance.capture_files(folder, 2)
    assert spec["case"] == CASE and spec["model_sha256"] == acceptance.CHECKPOINT
    assert spec["dressed_identity"] == WiredLayout.read(LAYOUT).identity
    sources = SOURCES + (
        [Path(__file__).with_name("joint_mount_chd_loop_microscope.py")] if rate else []
    )
    expected_sources = {
        p.name: acceptance.digest(recorded_source(path, p)) for p in sources
    }
    if name in ("rate-100", "rate-120"):
        old = out / "zero-neutral-acquisition.py"
        runner = "joint_mount_chd_loop_microscope.py"
        if spec["source_sha256"][runner] != expected_sources[runner]:
            expected_sources[runner] = acceptance.digest(old)
    assert spec["source_sha256"] == expected_sources
    m = spec["mount"]
    assert (m["inclination_deg"], m["azimuth_deg"], m.get("branch_k_nm_rad", 0)) == (
        2,
        170,
        rate,
    )
    neutral = (
        read(out / "root-setting.json")["selected"]["neutral_deg"]
        if name == "rate-120-adjusted"
        else 0
    )
    assert m.get("root_neutral_deg", 0) == neutral
    layout = CandidateLayout.read(LAYOUT)
    mount = (
        ElasticMount(2, 170, branch_k_nm_rad=rate, root_neutral_deg=neutral)
        if rate
        else DressedMount(2, 170)
    )
    live = read(folder / "result.json")
    assert live["assembly"] == layout.identity and live["model"] == "qwen2.5vl:3b"
    prof = read(folder / "site-profile.json")
    assert (
        prof["result_sha256"] == acceptance.digest(folder / "result.json")
        and prof["checkpoint"] == acceptance.CHECKPOINT
    )
    began, ended = [datetime.fromisoformat(spec[k]) for k in ("started_at", "ended_at")]
    replies = []
    for t in live["trace"]:
        info = receipt(t["reply"])
        assert info["result_id"] == t["result_id"] and info["resolved_models"] == [
            live["model"]
        ]
        assert began <= datetime.fromisoformat(t["reply"]["created_at"]) <= ended
        replies.append(info["result_id"])
    assert len(set(replies)) == len(replies) and replies
    enrolled, pin = rate_enrollment(CASE)
    task = read(enrolled)["cases"][CASE]
    assert cap["enrollment"] == pin
    budget = LoopBudget(layout)
    insertions = {}

    def observe(move, angles):
        budget.observe(move, angles)
        if name == "rate-120-adjusted" and move["phase"].startswith("insert "):
            station = move["phase"].split()[1]
            insertions.setdefault(move["operation_id"], (station, []))[1].append(angles)

    token = INSTALLATION.set(mount)
    try:
        reg = BearingRegistration(layout, foundation_matrices(), 125000)
        xml, _ = candidate_scene(layout, live["station_angles_deg"])
        model = mujoco.MjModel.from_xml_string(xml)
        model.opt.gravity[:] = mount.gravity
        assert m["scene_hashes"] == mount.scene_hashes and set(mount.scene_hashes) == {
            "workcell",
            "registration",
        }
        if rate:
            assert m["elastic_scenes"] == mount.elastic_scenes
        for built in (model, reg.model):
            mass = sum(
                float(v)
                for i, v in enumerate(built.body_mass)
                if built.body(i).name.startswith("dc-")
            )
            np.testing.assert_allclose(mass, 0.26707114375203, atol=1e-12)
            np.testing.assert_allclose(mass, m["observed_cable_mass_kg"], atol=1e-12)
            np.testing.assert_allclose(
                built.jnt_stiffness, np.array([3, 2, 1, 0]) * rate, atol=1e-12
            )
        np.testing.assert_allclose(
            np.degrees(model.qpos_spring), [neutral, 0, 0, 0], atol=1e-10
        )
        peak = m["peak"]
        demand, bare = native_witness(model, peak["pose_deg"], peak["contact_mm"])
        j = peak["joint"] - 1
        np.testing.assert_allclose(demand[j], peak["nm"], atol=1e-8, rtol=0)
        done = live["answer"]["outcome"] == "done"
        with installation(CASE, task):
            gate = verify_field(folder)
            assert gate["released"]
            check(
                CASE,
                root=path,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=mount.gravity,
                drive_duty=done,
                per_operation_duty=done,
                observe_positions=observe,
            )
            shutters = counterfactual(folder, task, live)
            if done:
                verify_index(folder, live, task)
        audit = read(folder / "audit.json")
        moves = live["arm_moves"]
        assert (
            shutters["max_shifted_rms_dn"] < 1.2
            and shutters["shifted_rms_dn"] < shutters["nominal_rms_dn"]
        )
        row = dict(
            model_replies=len(replies),
            outcome=live["answer"]["outcome"],
            operations=len(moves),
            last_phase=moves[-1]["phase"],
            frames=shutters["shutters"],
            moving_frames=audit["matched_moving_exposures"],
            highest_image_rms_dn=shutters["max_shifted_rms_dn"],
            active_s=audit["admitted_trajectory_seconds"],
            peak_screen_nm=peak["nm"],
            peak_pose_deg=peak["pose_deg"],
            peak_without_elastic_torque_nm=float(bare[j]),
            dressed_scene_sha256=sha256(xml.encode()).hexdigest(),
            observed_cable_mass_kg=mass,
            peak_loaded_socket_error_mm=audit["max_loaded_socket_error_mm"],
            peak_guide_loaded_drive_nm=audit["peak_guide_loaded_drive_nm"],
            drive_peak_nm=audit["peak_drive_command_nm"],
            route_budget=budget.report(),
        )
        if done:
            assert (
                live["passed"]
                and not live["fault"]
                and not m["refusal"]
                and moves[-1]["phase"] == "park"
            )
            assert all(x["lease"] and x["state"] == "completed" for x in moves)
            assert {x["phase"] for x in moves if x["phase"].startswith("turn ")} == {
                "turn " + k for k in live["final_dials"]
            }
            assert row["peak_loaded_socket_error_mm"] < 0.25
            row.update(
                steps=verify_steps(folder, live, require_anchor=True),
                maximum_unselected_dial_deg=passive_motion(folder),
                field_error_um=live["specimen_check"]["error_um"],
                drive_rms_nm=read(path / "drive-duty.json")["rms_command_nm"],
            )
            assert row["maximum_unselected_dial_deg"] <= DIAL_WINDOW_DEG
        else:
            assert (
                not live["passed"]
                and moves[-1]["state"] == "failed"
                and moves[-1]["effect"] == "none"
            )
            assert all(x["lease"] and x["state"] == "completed" for x in moves[:-1])
            assert (
                moves[-1]["error"]["mayHaveActed"] is False
                and live["answer"]["outcome"] == "unresolved"
            )
            refuse = m["refusal"]
            load, old = native_witness(model, refuse["pose_deg"], refuse["contact_mm"])
            j = refuse["joint"] - 1
            np.testing.assert_allclose(
                [load[j], old[j]],
                [refuse["nm"], m["first_overload"]["without_spring_nm"]],
                atol=1e-8,
                rtol=0,
            )
            assert (
                old[j] < 14 < load[j]
                and f"{load[j]:.6f}" in moves[-1]["error"]["message"]
            )
            readback = read(folder / "refusal-readback.json")
            assert (
                readback["readback_complete"]
                and readback["final_arm_operation"] == moves[-1]
            )
            row.update(
                first_overload=m["first_overload"],
                refusal=refuse,
                after_refusal=terminal_state(readback),
            )
        hist = read(folder / "mechanics.json")["reversal"]["history"]
        row["uncompensated_windup"] = free_tip(layout, moves, hist, rate, neutral)
        if name == "rate-120-adjusted":
            row["route_peak_from_recorded_angles_nm"] = budget.screened_demand(neutral)
            np.testing.assert_allclose(
                row["route_peak_from_recorded_angles_nm"], peak["nm"], atol=1e-8, rtol=0
            )
            # A second mounting use at the same azimuth can demand more torque
            # even at a pose clear of the arm structure and microscope fixtures.
            row["alternative_pose"] = alternative_pose(layout, model)
            row["guide_comparison"] = guide_comparison(
                layout,
                live["station_angles_deg"],
                read(folder / "mechanics.json"),
                insertions,
                rate,
            )
        return row, replies
    finally:
        INSTALLATION.reset(token)


def verify(out):
    ids = set()
    result = {}
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        for name, k in CASES.items():
            row, replies = verify_case(out, name, k)
            assert not ids.intersection(replies)
            ids.update(replies)
            result[name] = row
            acceptance.save(out / name / "verified.json", row)
        from joint_mount_chd_loop_setting import choose

        assert choose() == read(out / "root-setting.json")
        receipts = [
            read(out / "alternate-transfer" / f"neutral-{a}.json") for a in (0, 15)
        ]
        adjusted = result["rate-120-adjusted"]["alternative_pose"]
        clear, hold = receipts
        assert clear["assembly"] != hold["assembly"]
        assert clear["target_deg"] == hold["target_deg"] == adjusted["pose_deg"]
        assert (
            clear["operation"]["leaseId"] and clear["operation"]["state"] == "completed"
        )
        np.testing.assert_allclose(
            clear["final"]["value"], clear["target_deg"], atol=0.01
        )
        assert hold["operation"]["leaseId"] and hold["operation"]["state"] == "failed"
        assert (
            not hold["operation"]["error"]["mayHaveActed"]
            and hold["operation"]["effect"] == "none"
        )
        assert (
            hold["initial"]["value"] == hold["final"]["value"]
            and clear["peak"]["nm"] < 14 < hold["refusal"]["nm"]
        )
        assert adjusted["zero_neutral_nm"] < 14 < adjusted["adjusted_nm"]
        assert result["rate-120"]["outcome"] == "unresolved" and all(
            result[n]["outcome"] == "done"
            for n in ("bright", "rate-100", "rate-120-adjusted")
        )
        return result
    finally:
        REPLAY_MODEL_DIGEST.reset(token)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, nargs="?", default=OUT)
    p.add_argument("--case", choices=CASES)
    args = p.parse_args()
    if args.case:
        token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
        try:
            row, _ = verify_case(args.output, args.case, CASES[args.case])
            acceptance.save(args.output / args.case / "verified.json", row)
        finally:
            REPLAY_MODEL_DIGEST.reset(token)
    else:
        acceptance.save(args.output / "verification.json", verify(args.output))
