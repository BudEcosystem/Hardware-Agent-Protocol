"""Verify one camera outage from its original HMS receipts, dial samples and PNGs."""

import argparse
from datetime import datetime
import json
from pathlib import Path

from joint_mount_chd_camera_loss_trial import CASE, acceptance, InclinedMount
from joint_mount_chd_workcell_mount_verify import step_controller_sources
from joint_mount_chd_fractional_trial import installation
from joint_mount_chd_fractional_audit import counterfactual
from joint_mount_chd_reference_audit import rate_enrollment
from joint_mount_chd_parked_audit import verify as verify_parked
from joint_mount_chd_mount_cone import LAYOUT
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_site_enrollment import REPLAY_MODEL_DIGEST
from ollama_decision import receipt
from rack_bead_focus import replay


def read(path):
    return json.loads(path.read_bytes())


def verify(path):
    run = read(path / "run.json")
    folder = path / CASE
    assert run["state"] == "acquired" and run["model"] == acceptance.CHECKPOINT
    assert (run["inclination_deg"], run["azimuth_deg"]) == (2, 170)
    assert run["case"]["files"] == acceptance.capture_files(folder, 2)
    for name, expected in run["sources"].items():
        source = (
            Path(acceptance.__file__)
            if name == "acceptance.py"
            else Path(__file__).with_name(name)
        )
        candidates = [source]
        if name == "joint_mount_chd_camera_loss_trial.py":
            candidates.append(
                acceptance.MODULAR
                / "generated/post-mount/chd-20/arrangement-screen/mount-cone/microscope/camera-loss/baseline-trial.py"
            )
        if name == "joint_mount_chd_camera_steps.py":
            candidates.extend(step_controller_sources())
        assert any(p.is_file() and acceptance.digest(p) == expected for p in candidates)
    manifest, enrollment = rate_enrollment(CASE)
    assert run["case"]["enrollment"] == enrollment
    task = read(manifest)["cases"][CASE]
    live = read(folder / "result.json")
    report = read(folder / "executed-turn-readback.json")
    state = read(folder / "executed-turn-state.json")
    mode = run["mode"]
    assert mode in ("transient", "persistent", "stepped-first", "stepped-second")
    prior_steps = int(mode == "stepped-second")
    lost = read(folder / "camera-fault-injection.json")
    assert [i["count"] for i in lost] == ([8, 3] if mode == "persistent" else [8])
    assert lost[0]["playback_knob"] == "focus" and lost[0]["next_sample"] > 1
    ops = live["arm_moves"]
    assert [op["phase"] for op in ops] == [
        "park",
        "index focus",
        "insert focus",
    ] + [
        "turn focus"
    ] * (1 + prior_steps)
    assert all(op["lease"] and op["state"] == "completed" for op in ops)
    assert (
        report["phases"] == ops[1:]
        and report["final_arm_operation"] == ops[-1] == state["last_arm_operation"]
    )
    assert len({op["operation_id"] for op in ops}) == len(ops)
    assert live["fault"] == report["original_fault"] == state["original_fault"]
    assert live["answer"]["outcome"] == state["inspection_outcome"] == "unresolved"
    assert not live["passed"] and len(live["motion_bursts"]) == prior_steps
    (turn,) = [c for c in live["calls"] if c["name"] == "turn_knob"]
    assert (
        turn["result"]["error"] == live["fault"]
        and turn["args"]["target_deg"] == report["requested_deg"]
    )
    calls = live["calls"]
    assert [c["name"] for c in calls[calls.index(turn) + 1 :]] == ["stream_frames"]
    receipts = report["optical_actions"]
    assert len(receipts) == prior_steps + 2
    a, b = receipts[-2:]
    if mode.startswith("stepped"):
        (plan,) = read(folder / "camera-steps.json")
        commands = plan["planned_deg"]
        assert plan["target_deg"] == commands[-1] == report["requested_deg"] == -60
        assert all(
            abs(a - b) <= 8
            for a, b in zip([plan["before"]["value"][-1], *commands], commands)
        )
        assert len(commands) > prior_steps + 1
        issued = plan["steps"]
        assert [s["target_deg"] for s in issued] == commands[: prior_steps + 1]
        assert [s["state"] for s in issued] == ["acknowledged"] * prior_steps + [
            "unacknowledged"
        ]
        for i, step in enumerate(issued):
            assert abs(ops[3 + i]["target"][-1] - step["target_deg"]) <= 360 / 65536
        for action, step, motion in zip(
            receipts[:-2], issued[:-1], live["motion_bursts"], strict=True
        ):
            assert (
                step["camera_operation"] == action["operation"]
                and action["state"] == "completed"
            )
            assert action["result"] == [s["frame"] for s in motion["observations"]]
            assert (
                step["first_frame"] == action["result"][0]["frame_id"]
                and step["last_frame"] == action["result"][-1]["frame_id"]
            )
            assert action["result"][-1]["seq"] < lost[0]["camera_sequence"]
            assert (
                abs(json.loads(step["dials"]["value"])["focus"] - step["target_deg"])
                <= 2
            )
    assert (
        a["operation"] != b["operation"]
        and a["args"]["count"] == 8
        and b["args"]["count"] == 3
    )
    assert a["state"] == "failed" and a["result"]["error"]["bhmsCode"] == "DEVICE_FAULT"
    assert "simulated camera link unavailable" in a["result"]["error"]["message"]
    assert a["result"]["effect"] == "none" and not a["result"]["error"]["mayHaveActed"]
    assert b["result"] == calls[-1]["result"] == report["frames"]
    previous = [
        c["result"][-1]
        for c in calls[: calls.index(turn)]
        if c["name"] == "stream_frames"
    ][-1]
    assert previous["frame_id"] == report["prior_frame"]
    if mode.startswith("stepped") and run["sources"][
        "joint_mount_chd_camera_steps.py"
    ] != acceptance.digest(step_controller_sources()[-1]):
        assert plan["camera_anchor"] == previous["frame_id"]
        dial = plan["before_dials"]
        assert dial["quality"] == "valid"
        for step, action in zip(issued[:-1], receipts[:-2], strict=True):
            after = step["dials"]
            assert (
                after["epoch"] == dial["epoch"] and after["sequence"] > dial["sequence"]
            )
            assert datetime.fromisoformat(
                after["acquiredAt"]
            ) >= datetime.fromisoformat(dial["acquiredAt"])
            assert action["result"][0]["seq"] > previous["seq"]
            dial = after
    if mode == "persistent":
        assert (
            b["state"] == "failed"
            and b["result"]["error"]["bhmsCode"] == "DEVICE_FAULT"
        )
        assert not report["readback_complete"] and set(report["errors"]) == {"frames"}
        latest = previous
    else:
        assert (
            b["state"] == "completed"
            and report["readback_complete"]
            and not report["errors"]
        )
        images = b["result"]
        seq = [f["seq"] for f in images]
        assert (
            seq == list(range(seq[0], seq[0] + 3))
            and seq[0] > lost[0]["camera_sequence"] > previous["seq"]
        )
        latest = images[-1]
    assert (
        latest["frame_id"] == state["last_verified_frame"] == live["answer"]["frame_id"]
    )
    assert (
        state["standstill"] == "unconfirmed"
        and state["net_arm_endpoint"] == "different_endpoint"
    )
    model = read(folder / "mechanics.json")["reversal"]["history"]
    unit = 360 / 65536
    for row, idx in [(report["before"], 0), (report["after"], -1)]:
        assert row["quality"] == "valid"
        assert all(
            abs(round(x / unit) * unit - y) < 1e-8
            for x, y in zip(
                model[idx]["last_screened_output_deg"], row["value"], strict=True
            )
        )
    assert (
        report["after"]["epoch"] == report["before"]["epoch"]
        and report["after"]["sequence"] > report["before"]["sequence"]
    )
    samples = [report["before_dials"], *report["dial_samples"]]
    assert len(samples) == 10 and len({r["epoch"] for r in samples}) == 1
    for i, r in enumerate(samples):
        assert r["quality"] == "valid" and r["evidence"] == "simulated"
        if i:
            assert r["sequence"] > samples[i - 1][
                "sequence"
            ] and datetime.fromisoformat(r["acquiredAt"]) >= datetime.fromisoformat(
                samples[i - 1]["acquiredAt"]
            )
    positions = [json.loads(r["value"]) for r in samples]
    assert all(v == 0 for v in positions[0].values())
    assert all(p[k] == 0 for p in positions for k in ("stage_x", "stage_y", "light"))
    assert positions[-1] == report["dials"] == live["final_dials"]
    assert (
        positions[-1] == state["dials"]["delta_deg"]
        and state["dials"]["status"] == "changed"
    )
    assert (
        state["dials"]["continued_motion_observed"]
        and positions[-1]["focus"] < positions[1]["focus"] - 0.05
    )
    start, end = [datetime.fromisoformat(run[k]) for k in ("started_at", "ended_at")]
    assert live["trace"] and all(
        receipt(t["reply"])["result_id"] == t["result_id"]
        and start <= datetime.fromisoformat(t["reply"]["created_at"]) <= end
        and t["resolved_models"] == [live["model"]]
        for t in live["trace"]
    )
    profile = read(folder / "site-profile.json")
    assert profile["checkpoint"] == acceptance.CHECKPOINT and profile[
        "result_sha256"
    ] == acceptance.digest(folder / "result.json")
    with installation(CASE, task):
        assert verify_parked(folder)["released"]
        assert replay(folder, live) == read(folder / "replay.json")
        check(
            CASE,
            root=path,
            fixed_route=False,
            layout_path=LAYOUT,
            gravity_m_s2=InclinedMount(2, 170).gravity,
            missing_turn_burst=ops[-1]["operation_id"],
        )
    raw = counterfactual(folder, task, live)
    assert (
        raw["max_shifted_rms_dn"] < 1.2
        and raw["shifted_rms_dn"] < raw["nominal_rms_dn"]
    )
    assert raw["shutters"] == (3 if mode == "persistent" else 6) + 8 * prior_steps
    image_dials = live["transmission"]["exposure_dials"][latest["frame_id"]]
    image_difference = positions[-1]["focus"] - image_dials["focus"]
    if mode.startswith("stepped"):
        assert 0 < abs(positions[-1]["focus"] - positions[1]["focus"]) <= 8
        assert abs(positions[-1]["focus"]) <= 8 * (1 + prior_steps)
    else:
        assert (
            abs(image_difference) > 0.05
            and abs(positions[-1]["focus"] - positions[1]["focus"]) > 50
        )
    result = dict(
        last_verified_frame_focus_deg=image_dials["focus"],
        last_dial_minus_frame_focus_deg=image_difference,
        mode=mode,
        outcome="unresolved",
        arm_operations=len(ops),
        model_replies=len(live["trace"]),
        first_post_fault_focus_deg=positions[1]["focus"],
        last_observed_focus_deg=positions[-1]["focus"],
        additional_focus_travel_deg=positions[-1]["focus"] - positions[1]["focus"],
        dial_samples_after_fault=len(positions) - 1,
        standstill=state["standstill"],
        frames=raw["shutters"],
        post_fault_frames=0 if mode == "persistent" else 3,
        replayed_motion_samples=read(folder / "audit.json")["motion_samples"],
        missing_motion_burst=ops[-1]["operation_id"],
        run_sha256=acceptance.digest(path / "run.json"),
    )
    acceptance.save(path / "verification.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work_order", type=Path)
    args = parser.parse_args()
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        print(json.dumps(verify(args.work_order.resolve()), indent=2))
    finally:
        REPLAY_MODEL_DIGEST.reset(token)
