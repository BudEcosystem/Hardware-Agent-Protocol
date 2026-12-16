"""Replay a mounted microscope work order and check the terminal tool and camera evidence."""

import argparse
from datetime import datetime
import json
from pathlib import Path

import numpy as np
import mujoco
from joint_mount_chd_workcell_mount_trial import acceptance, CASE, SCENARIOS
from joint_mount_chd_site_enrollment import REPLAY_MODEL_DIGEST
from joint_mount_chd_reference_audit import rate_enrollment
from joint_mount_chd_fractional_trial import installation
from joint_mount_chd_fractional_audit import counterfactual, verify_index
from joint_mount_chd_parked_audit import verify as verify_field
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_trial import candidate_scene
from joint_mount_chd_mount_cone import LAYOUT, CandidateLayout
from ollama_decision import receipt


def read(path):
    return json.loads(path.read_bytes())


def step_controller_sources():
    folder = (
        acceptance.MODULAR
        / "generated/post-mount/chd-20/arrangement-screen/mount-cone/microscope/camera-loss"
    )
    return [
        Path(__file__).with_name("joint_mount_chd_camera_steps.py"),
        folder / "freshness-step-controller.py",
        folder / "first-step-controller.py",
    ]


def verify_steps(folder, live, *, require_anchor):
    plans = read(folder / "camera-steps.json")
    cameras = read(folder / "step-camera-operations.json")
    assert len({c["operation"] for c in cameras}) == len(cameras)
    moves = [m for m in live["arm_moves"] if m["phase"].startswith("turn ")]
    commands = [c for c in live["calls"] if c["name"] == "turn_knob"]
    index = 0
    max_step = 0
    last_frame = -1
    for plan, command in zip(plans, commands, strict=True):
        knob = plan["knob"]
        assert command["args"] == {"knob": knob, "target_deg": plan["target_deg"]}
        assert (
            "error" not in command["result"]
            and plan["planned_deg"][-1] == plan["target_deg"]
        )
        previous = plan["before"]["value"][-1]
        previous_dial = plan.get("before_dials")
        if require_anchor:
            assert previous_dial and previous_dial["quality"] == "valid"
            stationary = [
                f
                for c in live["calls"][
                    : next(i for i, c in enumerate(live["calls"]) if c is command)
                ]
                if c["name"] == "stream_frames"
                for f in c["result"]
            ]
            previous_frames = stationary + (
                [cameras[index - 1]["result"][-1]] if index else []
            )
            anchor = max(previous_frames, key=lambda f: f["seq"])
            assert anchor["frame_id"] == plan["camera_anchor"]
            last_frame = anchor["seq"]
        for target, step in zip(plan["planned_deg"], plan["steps"], strict=True):
            max_step = max(max_step, abs(target - previous))
            previous = target
            op, camera, burst = (
                moves[index],
                cameras[index],
                live["motion_bursts"][index],
            )
            assert (
                op["lease"]
                and op["state"] == "completed"
                and op["phase"] == "turn " + knob
            )
            assert step["state"] == "acknowledged" and step["target_deg"] == target
            assert abs(op["target"][-1] - target) <= 360 / 65536
            assert (
                step["camera_operation"] == camera["operation"]
                and camera["state"] == "completed"
            )
            images = [s["frame"] for s in burst["observations"]]
            assert (
                camera["args"] == {"count": 8}
                and len(images) == 8
                and images == camera["result"]
            )
            assert (
                step["first_frame"] == images[0]["frame_id"]
                and step["last_frame"] == images[-1]["frame_id"]
            )
            assert images[0]["seq"] > last_frame
            last_frame = images[-1]["seq"]
            assert step["dials"]["quality"] == "valid"
            if require_anchor:
                roller = step["dials"]
                assert (
                    roller["epoch"] == previous_dial["epoch"]
                    and roller["sequence"] > previous_dial["sequence"]
                )
                assert datetime.fromisoformat(
                    roller["acquiredAt"]
                ) >= datetime.fromisoformat(previous_dial["acquiredAt"])
                assert all(
                    f["frame_id"].rsplit("-", 1)[0]
                    == anchor["frame_id"].rsplit("-", 1)[0]
                    for f in images
                )
                previous_dial = roller
            assert abs(json.loads(step["dials"]["value"])[knob] - target) <= 2
            index += 1
    assert max_step <= 8 + 1e-10 and index == len(moves) == len(cameras) == len(
        live["motion_bursts"]
    )
    return dict(
        knob_requests=len(plans),
        acknowledged_steps=index,
        maximum_requested_step_deg=max_step,
        moving_frames=8 * index,
        checked_against_preceding_camera_and_dial=require_anchor,
    )


def verify(path):
    spec = read(path / "installation.json")
    folder = path / CASE
    if (
        spec["state"] != "acquired"
        or spec["model_sha256"] != acceptance.CHECKPOINT
        or spec["capture"]["files"] != acceptance.capture_files(folder, 2)
    ):
        raise ValueError("installation or acquisition receipt mismatch")
    incl, az = SCENARIOS[spec["scenario"]]
    t, a = np.radians([incl, az])
    gravity = -9.81 * np.array(
        [np.sin(t) * np.cos(a), np.sin(t) * np.sin(a), np.cos(t)]
    )
    np.testing.assert_allclose(spec["gravity_m_s2"], gravity, rtol=0, atol=1e-12)
    assert spec["force_radius_n"] == 10 and spec["contact_range_mm"] == [25, 50]
    for name, h in spec["source_sha256"].items():
        sources = [Path(__file__).with_name(name)]
        if name == "joint_mount_chd_foundation_registration.py":
            sources.append(acceptance.MODULAR / "generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/original-home-registration.py")
        if name == "acceptance.py":
            sources.append(Path(acceptance.__file__))
        if name == "joint_mount_chd_workcell_mount_trial.py":
            sources.extend(
                [
                    path.parent / "initial-runner.py",
                    path.parent / "readback-runner.py",
                    path.parent / "terminal-runner.py",
                    path.parent / "sealed-runner.py",
                ]
            )
        if name == "joint_mount_chd_refusal_readback.py":
            sources.extend(
                [
                    path.parent / "initial-readback.py",
                    path.parent / "operator-readback.py",
                    path.parent / "sealed-readback.py",
                ]
            )
        if name == "joint_mount_chd_camera_steps.py":
            sources.extend(step_controller_sources())
        if not any(f.exists() and acceptance.digest(f) == h for f in sources):
            raise ValueError("missing enrolled source " + name)
    manifest, pin = rate_enrollment(CASE)
    assert pin == spec["capture"]["enrollment"]
    task = read(manifest)["cases"][CASE]
    live = read(folder / "result.json")
    history = read(folder / "mechanics.json")["reversal"]["history"]
    moves = live["arm_moves"]
    layout = CandidateLayout.read(LAYOUT)
    assert live["assembly"] == layout.identity
    xml, _ = candidate_scene(layout, live["station_angles_deg"])
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.gravity[:] = gravity
    d = mujoco.MjData(model)
    peak = spec["model"]["peak"]
    d.qpos[:] = np.radians(peak["pose_deg"])
    mujoco.mj_forward(model, d)
    jac = np.empty((3, model.nv))
    tcp = d.site("tcp")
    point = tcp.xpos + peak["contact_mm"] * 0.001 * tcp.xmat.reshape(3, 3)[:, 2]
    mujoco.mj_jac(model, d, jac, None, point, model.body("flange").id)
    demand = abs(d.qfrc_bias) + 10 * np.linalg.norm(jac, axis=0)
    np.testing.assert_allclose(demand[peak["joint"] - 1], peak["nm"], atol=1e-8, rtol=0)
    trace = live["trace"]
    assert trace and all(
        receipt(t["reply"])["result_id"] == t["result_id"]
        and t["resolved_models"] == [live["model"]]
        for t in trace
    )
    if "started_at" in spec:
        began, ended = [
            datetime.fromisoformat(spec[k]) for k in ("started_at", "ended_at")
        ]
        assert all(
            began <= datetime.fromisoformat(t["reply"]["created_at"]) <= ended
            for t in trace
        )
        assert len({t["result_id"] for t in trace}) == len(trace)
        profile = read(folder / "site-profile.json")
        assert profile["checkpoint"] == acceptance.CHECKPOINT and profile[
            "result_sha256"
        ] == acceptance.digest(folder / "result.json")
    with installation(CASE, task):
        assert verify_field(folder)["released"]
        check(
            CASE,
            root=path,
            layout_path=LAYOUT,
            fixed_route=False,
            gravity_m_s2=gravity,
            drive_duty=spec["scenario"] in ("shallow", "shallow-stepped"),
        )
    shutter = counterfactual(folder, task, live)
    assert (
        shutter["max_shifted_rms_dn"] < 1.2
        and shutter["nominal_rms_dn"] > shutter["shifted_rms_dn"]
    )
    info = read(folder / "audit.json")
    final = live["answer"]
    result = dict(
        scenario=spec["scenario"],
        outcome=final["outcome"],
        frames=shutter["shutters"],
        motion_frames=info["matched_moving_exposures"],
        operations=len(moves),
        model_replies=len(trace),
        field_shift_rms_dn=shutter["shifted_rms_dn"],
        peak_static_nm=peak["nm"],
        evaluated_demands=spec["model"]["evaluations"],
        last_phase=moves[-1]["phase"],
        terminal_dials=live["final_dials"],
    )
    expected = {
        "shallow": ("done", "park"),
        "shallow-stepped": ("done", "park"),
        "adverse": ("unresolved", "index focus"),
        "early-readback": ("unresolved", "index focus"),
        "stage": ("unresolved", "insert stage_x"),
    }
    assert (final["outcome"], moves[-1]["phase"]) == expected[spec["scenario"]]
    if final["outcome"] == "done":
        assert (
            spec["scenario"] in ("shallow", "shallow-stepped")
            and live["passed"]
            and not live["fault"]
        )
        assert all(m["state"] == "completed" for m in moves) and peak["nm"] <= 14
        gate = read(folder / "parked-gate.json")
        verify_index(folder, live, task)
        if spec["scenario"] == "shallow-stepped":
            old_steps = (
                acceptance.MODULAR
                / "generated/post-mount/chd-20/arrangement-screen/mount-cone/microscope/camera-loss/first-step-controller.py"
            )
            require_anchor = spec["source_sha256"][
                "joint_mount_chd_camera_steps.py"
            ] != acceptance.digest(old_steps)
            result["step_evidence"] = verify_steps(
                folder, live, require_anchor=require_anchor
            )
            result["specimen_error_um"] = live["specimen_check"]["error_um"]
        assert (
            max(abs(np.array(gate["estimated_shift_px"]) - task["installation_xy_px"]))
            < 0.05
        )
    else:
        assert (
            spec["scenario"] != "shallow"
            and final["outcome"] == "unresolved"
            and not live["passed"]
        )
        last = moves[-1]
        assert (
            last["state"] == "failed"
            and last["effect"] == "none"
            and last["error"]["mayHaveActed"] is False
        )
        assert all(m["state"] == "completed" for m in moves[:-1])
        assert peak["nm"] > 14 and f'{peak["nm"]:.6f}' in last["error"]["message"]
        turns = [
            (i, c) for i, c in enumerate(live["calls"]) if c["name"] == "turn_knob"
        ]
        assert (
            all("error" not in c["result"] for _, c in turns[:-1])
            and "error" in turns[-1][1]["result"]
        )
        final_dials = dict.fromkeys(live["final_dials"], 0.0)
        for _, c in turns[:-1]:
            final_dials[c["args"]["knob"]] = c["result"]["dial_deg"]
        assert final_dials == live["final_dials"]
        rb = folder / "refusal-readback.json"
        if spec["scenario"] in ("early-readback", "stage") and not rb.exists():
            raise ValueError("missing required post-refusal observations")
        if rb.exists():
            report = read(rb)
            assert (
                report["phases"] == moves[-len(report["phases"]) :]
                and report["final_arm_operation"] == last
            )
            assert report["dials"] == final_dials
            if "readback_complete" in report:
                assert report["readback_complete"] and not report["errors"]
            before, after_observation = report["before"], report["after"]
            assert (
                before["epoch"] == after_observation["epoch"]
                and before["quality"] == after_observation["quality"] == "valid"
            )
            assert after_observation["sequence"] > before[
                "sequence"
            ] and datetime.fromisoformat(
                after_observation["acquiredAt"]
            ) >= datetime.fromisoformat(
                before["acquiredAt"]
            )
            earlier_frames = [
                f
                for c in live["calls"][: turns[-1][0]]
                if c["name"] == "stream_frames"
                for f in c["result"]
            ]
            assert (
                earlier_frames
                and report["prior_frame"] == earlier_frames[-1]["frame_id"]
            )
            seq = [f["seq"] for f in report["frames"]]
            assert (
                seq == list(range(seq[0], seq[0] + 3))
                and seq[0] > earlier_frames[-1]["seq"]
            )
            after = live["calls"][turns[-1][0] + 1 :]
            assert [c["name"] for c in after] == ["read_dials", "stream_frames"]
            assert after[1]["result"] == report["frames"] and len(report["frames"]) == 3
            assert report["prior_frame"] not in [
                f["frame_id"] for f in report["frames"]
            ]
            assert final["frame_id"] == report["frames"][-1]["frame_id"]
            count = 360 / 65536

            # The device publishes the paired output encoder observation for each
            # committed move. Rejected simulation samples never publish a pose.
            def observed(index):
                return (
                    np.rint(
                        np.asarray(history[index]["last_screened_output_deg"]) / count
                    )
                    * count
                    if index >= 0
                    else np.zeros(4)
                )

            np.testing.assert_allclose(
                report["after"]["value"], observed(len(moves) - 2), atol=1e-8, rtol=0
            )
            np.testing.assert_allclose(
                report["before"]["value"],
                observed(len(moves) - len(report["phases"]) - 1),
                atol=1e-8,
                rtol=0,
            )
            result.update(
                committed_phases_within_failed_request=[
                    m["phase"] for m in report["phases"][:-1]
                ],
                compound_pose_change_deg=float(
                    max(
                        abs(
                            np.array(report["before"]["value"])
                            - report["after"]["value"]
                        )
                    )
                ),
                fresh_frames=3,
            )
    if "terminal_state_sha256" in spec:
        from joint_mount_chd_refusal_state import terminal_state

        state = read(path / "terminal-state.json")
        assert (
            acceptance.digest(path / "terminal-state.json")
            == spec["terminal_state_sha256"]
        )
        assert state == terminal_state(read(folder / "refusal-readback.json"))
        expected = (
            "different_endpoint"
            if result["compound_pose_change_deg"] > 360 / 65536
            else "same_endpoint"
        )
        assert state["net_arm_endpoint"] == expected
        result["net_arm_endpoint"] = expected
    acceptance.save(path / "mount-audit.json", result)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work_order", type=Path)
    args = cli.parse_args()
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        print(json.dumps(verify(args.work_order.resolve()), indent=2))
    finally:
        REPLAY_MODEL_DIGEST.reset(token)
