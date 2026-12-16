"""Acquire or independently replay a model-backed stepped microscope work order."""

import argparse
import asyncio
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from joint_mount_chd_claude_trial import (
    CASE,
    MODEL,
    LOCAL,
    REPLAY_MODEL_DIGEST,
    acceptance,
    installation,
    rate_enrollment,
    run,
    read,
)
from joint_mount_chd_claude_provider import parse_reply
from joint_mount_chd_camera_loss import compare_dials, dial_values
from joint_mount_chd_refusal_state import endpoint_summary
from joint_mount_chd_fractional_audit import counterfactual, verify_phase, verify_index
from joint_mount_chd_mount_cone import LAYOUT, CandidateLayout
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_visual import render
from joint_mount_chd_native_spot import refine
from joint_mount_chd_provider_hold_load import holding_load
from joint_mount_chd_workcell_mount import InclinedMount
from joint_mount_chd_workcell_mount_verify import step_controller_sources, verify_steps
from ollama_decision import receipt
from rack_bead_focus import replay


def verify_inference(meta, live, attempts):
    trace = live["trace"]
    local = [row for row in trace if row["provider"] == "ollama"]
    assert trace[: len(local)] == local
    if meta["after_local_survey"]:
        assert meta["local_survey_checkpoint"] == acceptance.CHECKPOINT
        assert 1 <= len(local) <= 2
        if attempts or live["arm_moves"]:
            assert local[-1].get("action") == "survey_focus"
        else:
            assert live["answer"]["outcome"] == "unresolved"
        for i, row in enumerate(local):
            assert receipt(row["reply"])["result_id"] == row["result_id"]
            t = datetime.fromisoformat(row["reply"]["created_at"])
            assert (
                datetime.fromisoformat(meta["started_at"])
                <= t
                <= datetime.fromisoformat(meta["ended_at"])
            )
            try:
                result = json.loads(row["reply"]["message"]["content"])
                assert isinstance(result, dict) and set(result) == set(
                    row["required_fields"]
                )
                action = result["action"]
                assert action in row["choices"] and (
                    "reason" not in result or isinstance(result["reason"], str)
                )
            except (AssertionError, ValueError, TypeError, KeyError):
                assert row.get("invalid_action") and "action" not in row
            else:
                assert action == row["action"] and i == len(local) - 1
            if i:
                assert local[i - 1].get("retry") == "action only" and row[
                    "required_fields"
                ] == ["action"]
                assert row["prompt"] == local[i - 1]["prompt"]
            assert row["choices"] == ["survey_focus", "hold"] and row[
                "resolved_models"
            ] == [LOCAL]
    else:
        assert not local and meta["local_survey_checkpoint"] is None
    assert live["model"] == meta["model"] == MODEL and len(
        {row["result_id"] for row in trace}
    ) == len(trace)
    assert attempts or (local and live["answer"]["outcome"] == "unresolved")
    last = datetime.fromisoformat(meta["started_at"])
    accepted = []
    for i, a in enumerate(attempts):
        start, end = [datetime.fromisoformat(a[k]) for k in ("started_at", "ended_at")]
        assert last <= start <= end <= datetime.fromisoformat(meta["ended_at"])
        last = end
        assert a["provider"] == meta["provider"] and a["model"] == MODEL
        if a["state"] == "unavailable":
            if a["code"] == "weekly_limit":
                assert (
                    a["provider"] == "claude-code"
                    and a["cli_error"]["is_error"]
                    and a["cli_error_uuid"]
                )
                assert a["cli_error"]["weekly_limit_text"] == "weekly limit"
            elif a["code"] == "authentication_error":
                assert a["provider"] == "anthropic-api" and a["http_status"] == 401
            assert (
                i == len(attempts) - 1
                and "result_id" not in a
                and "reply" not in a
                and a["code"]
            )
        else:
            assert a["state"] == "answered"
            accepted.append(a)
    for t, a in zip(trace[len(local) :], accepted, strict=True):
        rid, answer = parse_reply(a["provider"], a["reply"], MODEL)
        assert rid == a["result_id"] == t["result_id"] and t["reply"] == a["reply"]
        assert (
            t["provider"] == a["provider"]
            and t["resolved_models"] == [MODEL]
            and t["prompt"] == a["prompt"]
        )
        if a["preview_sha256"] is None:
            assert (
                answer == {"action": t["action"]}
                and t["action"]
                in t["choices"]
                == a["schema"]["properties"]["action"]["enum"]
            )
        else:
            assert (
                answer == t["coarse_measurement"]
                and t["preview_sha256"] == a["preview_sha256"]
            )
    return len(local), len(accepted)


def verify_model_inputs(folder, live, attempts):
    frames = {
        f["frame_id"]: f
        for call in live["calls"]
        if call["name"] == "stream_frames" and isinstance(call["result"], list)
        for f in call["result"]
    }
    successful = {
        t["result_id"]: t for t in live["trace"] if t.get("provider") != "ollama"
    }
    for a in attempts:
        if a["preview_sha256"] is None:
            obs = json.loads(a["prompt"][a["prompt"].index("{") :])
            fid = obs["frame_id"]
            assert (
                obs["peak_dn"] == frames[fid]["peak_dn"]
                and obs["dials"] == live["transmission"]["exposure_dials"][fid]
            )
            continue
        observation = successful[a["result_id"]] if a["state"] == "answered" else None
        fid = (
            observation["frame_id"]
            if observation
            else read(folder / "provider-readback.json")["prior_frame"]
        )
        raw = (folder / "frames" / (fid + ".png")).read_bytes()
        assert sha256(raw).hexdigest() == frames[fid]["sha256"]
        preview = (folder / "visual-inputs" / (fid + ".png")).read_bytes()
        assert (
            render(raw) == preview
            and sha256(preview).hexdigest() == a["preview_sha256"]
        )
        if observation:
            assert observation["source_sha256"] == frames[fid]["sha256"]
            assert refine(raw, observation["coarse_measurement"]) == (
                observation["visual_measurement"],
                observation["native_spot_fit"],
            )


def verify_hold(folder, live, attempts):
    r = read(folder / "provider-readback.json")
    a = attempts[-1]
    assert (
        a["state"] == "unavailable"
        and r["code"] == a["code"]
        and r["provider"] == a["provider"]
    )
    assert live["answer"]["outcome"] == "unresolved" and not live["passed"]
    assert live["answer"]["reason"] == f'{a["provider"]} unavailable ({a["code"]})'
    assert r["readback_complete"] and not r["errors"]
    assert r["move_count"] == len(live["arm_moves"])
    mechanics = read(folder / "mechanics.json")["reversal"]
    encoder_count = 360 / 65536
    expected = (
        np.rint(np.array(mechanics["final_output_deg"]) / encoder_count) * encoder_count
    )
    for sample in (r["before"], r["after"]):
        np.testing.assert_allclose(sample["value"], expected, atol=1e-8, rtol=0)
    calls = live["calls"]
    later = calls[r["call_count"] :]
    assert [c["name"] for c in later] == ["read_dials", "stream_frames"]
    assert (
        later[0]["result"]
        == r["dials"]
        == live["final_dials"]
        == dial_values(r["after_dials"])
    )
    assert (
        r["endpoint"] == endpoint_summary(r["before"], r["after"])
        and r["endpoint"]["net_arm_endpoint"] == "same_endpoint"
    )
    assert (
        r["dial_change"] == compare_dials(r["before_dials"], [r["after_dials"]])
        and r["dial_change"]["status"] == "within_window"
    )
    assert all(v == 0 for v in r["dial_change"]["delta_deg"].values())
    end, start = datetime.fromisoformat(a["ended_at"]), datetime.fromisoformat(
        a["started_at"]
    )
    for before, after in [
        (r["before"], r["after"]),
        (r["before_dials"], r["after_dials"]),
    ]:
        assert (
            datetime.fromisoformat(before["acquiredAt"])
            <= start
            <= end
            <= datetime.fromisoformat(after["acquiredAt"])
        )
    prior = [
        c["result"][-1]
        for c in calls[: r["call_count"]]
        if c["name"] == "stream_frames"
    ][-1]
    assert prior["frame_id"] == r["prior_frame"]
    burst = later[1]["result"]
    assert burst == r["frames"] and len(burst) == 3 and burst[0]["seq"] > prior["seq"]
    assert [f["seq"] for f in burst] == list(
        range(burst[0]["seq"], burst[0]["seq"] + 3)
    )
    for f in burst:
        assert f["frame_id"].rsplit("-", 1)[0] == prior["frame_id"].rsplit("-", 1)[0]
        assert live["transmission"]["exposure_dials"][f["frame_id"]] == r["dials"]
    assert live["answer"]["frame_id"] == burst[-1]["frame_id"]
    if a["preview_sha256"]:
        raw = (folder / "frames" / (prior["frame_id"] + ".png")).read_bytes()
        assert sha256(raw).hexdigest() == prior["sha256"]
        preview = (folder / "visual-inputs" / (prior["frame_id"] + ".png")).read_bytes()
        assert (
            preview == render(raw)
            and sha256(preview).hexdigest() == a["preview_sha256"]
        )
    else:
        obs = json.loads(a["prompt"][a["prompt"].index("{") :])
        assert obs["frame_id"] == prior["frame_id"]
    return dict(
        kind="camera_image" if a["preview_sha256"] else "action_selection",
        reason=a["code"],
        arm_operations_after_failure=0,
        terminal_dials=r["dials"],
        fresh_post_failure_frames=len(burst),
    )


def verify(path):
    meta = read(path / "run.json")
    folder = path / CASE
    assert meta["state"] == "acquired" and meta["files"] == acceptance.capture_files(
        folder, 2
    )
    for name, h in meta["sources"].items():
        source = (
            acceptance.WORKCELL / name
            if name == "claude_api.py"
            else Path(__file__).with_name(name)
        )
        if name == "joint_mount_chd_camera_steps.py":
            assert any(acceptance.digest(p) == h for p in step_controller_sources())
        else:
            assert acceptance.digest(source) == h
    live = read(folder / "result.json")
    assert live["assembly"] == CandidateLayout.read(LAYOUT).identity
    manifest, pin = rate_enrollment(CASE)
    spec = read(manifest)
    task = spec["cases"][CASE]
    ref = read(folder / "reference-transport.json")
    assert ref["timing"] == task["timing"] and ref["enrollment"] == pin
    profile = read(folder / "site-profile.json")
    assert profile["enrollment"] == pin and profile[
        "result_sha256"
    ] == acceptance.digest(folder / "result.json")
    attempts = read(folder / "provider-attempts.json")
    assert meta["provider"] in {"claude-code", "anthropic-api"}
    local, claude = verify_inference(meta, live, attempts)
    verify_model_inputs(folder, live, attempts)
    hold = (
        verify_hold(folder, live, attempts)
        if attempts and attempts[-1]["state"] == "unavailable"
        else None
    )
    gate = read(folder / "parked-gate.json")
    first = live["trace"][0] if live["trace"] else attempts[0]
    obs = json.loads(first["prompt"][first["prompt"].index("{") :])
    assert obs["parked_field"] == gate and obs["frame_id"] == gate["frames"][-1]
    mount = InclinedMount(2, 170)
    assert meta["mount"]["inclination_deg"] == 2 and meta["mount"]["azimuth_deg"] == 170
    with installation(CASE, task):
        assert verify_phase(folder, task, spec, gate) == gate["released"] is True
        assert read(folder / "replay.json") == replay(folder, live)
        if live["arm_moves"]:
            check(
                CASE,
                root=path,
                fixed_route=False,
                layout_path=LAYOUT,
                gravity_m_s2=mount.gravity,
                initial_survey_model=LOCAL if meta["after_local_survey"] else None,
            )
        else:
            history = read(folder / "mechanics.json")["reversal"]
            assert (
                not ref["segments"]
                and not history["history"]
                and not live["motion_bursts"]
            )
            assert history["final_output_deg"] == [0] * 4 and all(
                v == 0 for v in live["final_dials"].values()
            )
    steps = verify_steps(folder, live, require_anchor=True)
    shutters = counterfactual(folder, task, live)
    assert shutters["max_shifted_rms_dn"] < 1.2
    if hold:
        status = "verified_provider_hold"
    elif live["passed"] and live["answer"]["outcome"] == "done":
        verify_index(folder, live, task)
        assert (
            claude > 0
            and steps["knob_requests"] > 0
            and live["arm_moves"][-1]["phase"] == "park"
        )
        assert set(
            c["args"]["knob"] for c in live["calls"] if c["name"] == "turn_knob"
        ) == {"focus", "stage_x", "stage_y", "light"}
        assert (
            not live["fault"]
            and np.linalg.norm(live["specimen_check"]["error_voxels"][:2]) <= 1.5
        )
        status = "verified_completed_inspection"
    else:
        status = "unresolved_inspection"
    report = dict(
        status=status,
        inspection_completed=status == "verified_completed_inspection",
        provider=meta["provider"],
        claude_responses=claude,
        local_model_responses=local,
        local_accepted_decisions=sum(
            1 for t in live["trace"] if t["provider"] == "ollama" and "action" in t
        ),
        arm_operations=len(live["arm_moves"]),
        frames=shutters["shutters"],
        pixel_rms_dn=shutters["shifted_rms_dn"],
        step_evidence=steps,
        hold=hold,
        endpoint_load=(
            holding_load(live, read(folder / "provider-readback.json"), meta["mount"])
            if hold
            else None
        ),
        acquisition_sha256=acceptance.digest(path / "run.json"),
    )
    acceptance.save(path / "verification.json", report)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    acquire = sub.add_parser("run")
    acquire.add_argument("provider", choices=["anthropic-api", "claude-code"])
    acquire.add_argument("--after-local-survey", action="store_true")
    for mode in (acquire, sub.add_parser("verify")):
        mode.add_argument("path", type=Path)
        mode.add_argument("--require-completion", action="store_true")
    args = cli.parse_args()
    path = args.path.resolve()
    if args.command == "run":
        asyncio.run(run(path, args.provider, args.after_local_survey))
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        report = verify(path)
    finally:
        REPLAY_MODEL_DIGEST.reset(token)
    print(json.dumps(report, indent=2))
    return (
        2
        if (args.command == "run" or args.require_completion)
        and not report["inspection_completed"]
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
