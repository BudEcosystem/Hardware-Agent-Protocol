"""Reconstruct the load-side angles from motor dynamics and audit live microscope frames."""

import argparse
from itertools import product
import json

import numpy as np

from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_reversal_sweep import DEST, TRACE
from joint_mount_chd_trial import candidate_scene
from twin import DT, Twin
from pickup_rack import world_point, HEIGHT, RADIUS, LENGTH


def read(path):
    return json.loads(path.read_bytes())


def check(
    case,
    *,
    root=DEST,
    fixed_route=True,
    layout_path=None,
    gravity_m_s2=None,
    missing_turn_burst=None,
    drive_duty=False,
    initial_survey_model=None,
    per_operation_duty=False,
    observe_positions=None,
):
    folder = root / case
    live = read(folder / "result.json")
    mech = read(folder / "mechanics.json")
    camera = read(folder / "replay.json")
    layout = CandidateLayout.read(layout_path or root.parent / "layout.json")
    assert live["assembly"] == mech["assembly"] == layout.identity
    assert (
        mech["scanner_enrollment_pin"]
        == live["installation_evidence"]["multi_camera_scanner"]["enrollment"]
    )
    model = mech["reversal"]
    width = np.broadcast_to(model["full_width_arcmin"], (4,)) / 60
    half = width / 2
    datum = half * np.array(model["home_flank"])
    xml, geoms = candidate_scene(layout, live["station_angles_deg"])

    if drive_duty and not all(op["state"] == "completed" for op in live["arm_moves"]):
        raise ValueError("torque duty needs a complete committed trajectory")
    effort_segments = []
    operation_spans = []
    initial_peaks = np.zeros(layout.axes)

    class Replay(Twin):
        def build_scene(self, layout):
            return xml, geoms

        def screen(self, d, static):
            if drive_duty:
                if d.time == 0:
                    np.maximum(initial_peaks, abs(d.ctrl), out=initial_peaks)
                    effort_segments.append([])
                else:
                    effort_segments[-1].append(d.ctrl.copy())

    replay = Replay(layout)
    if gravity_m_s2 is not None:
        replay.model.opt.gravity[:] = gravity_m_s2
        replay.output_weights = (
            replay.model.body_subtreemass[replay.output_ids, None]
            * replay.model.opt.gravity
        )
    recorded_transport = None
    if (folder / "reference-transport.json").exists():
        from joint_mount_chd_reference_audit import transport

        replay.reference_transport, recorded_transport = transport(folder)
    bursts = iter(live["motion_bursts"])
    if missing_turn_burst is not None:
        last = live["arm_moves"][-1]
        proof = read(folder / "executed-turn-readback.json")
        (action,) = [
            c
            for c in proof["optical_actions"]
            if c["args"] == {"count": 8} and c["state"] == "failed"
        ]
        assert (
            last["operation_id"] == missing_turn_burst
            and last == proof["final_arm_operation"]
            and last["phase"] == "turn " + proof["knob"]
            and last["state"] == "completed"
            and action["name"] == "stream_frames"
            and action["args"] == {"count": 8}
            and action["state"] == "failed"
            and "error" in action["result"]
            and live["fault"]
            and live["answer"]["outcome"] == "unresolved"
        )
    prev_u = np.zeros(4)
    previous_slack = -datum.copy()
    last_output = np.zeros(4)
    image_error = largest_endpoint = peak_takeup_shift = 0.0
    exposures = ticks = takeup = steps = admitted_steps = preloads = 0
    intervals = {}
    ids = [r["result_id"] for r in live["trace"]]
    assert ids and len(set(ids)) == len(ids)
    for row in live["trace"]:
        expected = live["model"]
        if initial_survey_model and row.get("provider") == "ollama":
            assert row["choices"] == ["survey_focus", "hold"]
            assert row.get("action") == "survey_focus" or "invalid_action" in row
            expected = initial_survey_model
        assert row["resolved_models"] == [expected]
    for row in live["trace"]:
        if row.get("provider") == "ollama":
            from ollama_decision import receipt

            assert receipt(row["reply"])["result_id"] == row["result_id"]

    for move, h in zip(live["arm_moves"], model["history"], strict=True):
        first_segment = len(effort_segments)
        assert h["operation_id"] == move["operation_id"] and move["lease"]
        assert h["accepted"] == (move["state"] == "completed")
        np.testing.assert_allclose(
            last_output, h["initial_output_deg"], atol=1e-8, rtol=0
        )
        segments = h.get("segments") or [
            dict(
                kind="nominal",
                initial_upstream_deg=prev_u,
                target_upstream_deg=move["target"],
                samples=h["samples"],
            )
        ]
        # Early trial records retained completed submoves and the total number
        # of screened ticks. Reconstruct the requested partial travel independently.
        missing = h["samples"] - sum(seg["samples"] for seg in segments)
        if missing:
            assert not h["accepted"] and segments[-1]["kind"] == "take up"
            quantum = 360 / 65536
            origin = np.rint(last_output / quantum) * quantum
            target = np.asarray(move["target"])
            delta = target - origin
            radius = np.asarray(model["calibrated_takeup_arcmin"]) / 120
            bias = radius * (np.asarray(model["home_flank"]) + np.sign(delta))
            travel = np.where(abs(delta) > quantum / 2, target + bias, prev_u)
            segments = [
                *segments,
                dict(
                    kind="partial travel", target_upstream_deg=travel, samples=missing
                ),
            ]
        output = []
        lag = previous_slack.copy()
        u = prev_u.copy()
        for s in segments:
            trace = []
            np.testing.assert_allclose(
                s.get("initial_upstream_deg", u), u, atol=1e-8, rtol=0
            )
            try:
                replay.move(
                    u, s["target_upstream_deg"], samples=trace, sensor_tracking=True
                )
            except ValueError as exc:
                if (
                    h["accepted"]
                    or s["samples"] != 0
                    or trace
                    or str(exc) != h["reason"]
                ):
                    raise
                assert move["error"]["message"] == str(exc) and s is segments[-1]
                np.testing.assert_allclose(
                    s["output_deg"],
                    output[-1] if output else last_output,
                    atol=1e-7,
                    rtol=0,
                )
                break
            us = np.asarray([p for p, _ in trace])
            if h["accepted"]:
                assert len(us) == s["samples"]
            else:
                us = us[: s["samples"]]
            steps += max(0, len(us) - 1)
            if h["accepted"]:
                admitted_steps += max(0, len(us) - 1)
            begin = len(output)
            for v in us:
                # Incremental slack evolves with motor travel until a flank is hit.
                # This uses no state or clipping bounds from the tested follower.
                lag = np.minimum(half, np.maximum(-half, lag + (v - u)))
                output.append(v - lag - datum)
                u = v
            if observe_positions is not None and len(us):
                observe_positions(move, np.asarray(output[begin:]))
            for item in s.get("observed_flanks_deg", []):
                branch, axis = item["branch"], item["axis"]
                lo, hi = item["interval_deg"]
                simulated = datum[axis] + (2 * branch - 1) * half[axis]
                assert lo - 1e-10 <= simulated <= hi + 1e-10
                old = intervals.get((branch, axis), [-np.inf, np.inf])
                assert lo >= old[0] - 1e-10 and hi <= old[1] + 1e-10
                intervals[branch, axis] = [lo, hi]
            if "output_deg" in s:
                np.testing.assert_allclose(
                    output[-1], s["output_deg"], atol=1e-7, rtol=0
                )
            if s["kind"] == "take up":
                preloads += 1
                takeup += len(us)
                peak_takeup_shift = max(
                    peak_takeup_shift,
                    float(np.abs(np.asarray(output[begin:]) - output[begin]).max()),
                )
        assert len(output) == h["samples"]
        np.testing.assert_allclose(
            output[-1] if output else last_output,
            h["last_screened_output_deg"],
            atol=1e-7,
            rtol=0,
        )
        ticks += len(output)
        if per_operation_duty:
            operation_spans.append((move, first_segment, len(effort_segments)))
        if not h["accepted"]:
            assert not move["error"]["mayHaveActed"] and move["effect"] == "none"
            continue
        previous_slack, prev_u, last_output = lag, u, output[-1]
        largest_endpoint = max(
            largest_endpoint, float(max(abs(last_output - move["target"])))
        )
        if move["phase"].startswith("turn "):
            if (
                missing_turn_burst is not None
                and move["operation_id"] == missing_turn_burst
            ):
                # The endpoint rejected this camera burst. The motor, encoder and
                # reference-packet reconstructions above still cover every sample.
                continue
            burst = next(bursts)
            assert burst["knob"] == move["phase"].split()[1]
            for shot in burst["observations"]:
                frame = shot["frame"]
                assert frame["sha256"] == digest(
                    folder / "frames" / (frame["frame_id"] + ".png")
                )
                image_error = max(
                    image_error,
                    abs(output[shot["wrist_sample"]][-1] - shot["wrist_deg"]),
                )
                exposures += 1
    if recorded_transport is not None:
        assert (
            replay.reference_transport.segments == recorded_transport
            and recorded_transport
        )
    assert next(bursts, None) is None
    assert image_error < 1e-7 and exposures == camera["during_motion"]
    np.testing.assert_allclose(
        last_output, model["final_output_deg"], atol=1e-7, rtol=0
    )
    passed = live["answer"]["outcome"] == "done"
    if not fixed_route:
        assert exposures == 8 * len(live["motion_bursts"])
        assert camera["positions"] == sum(
            len(c["result"])
            for c in live["calls"]
            if c["name"] == "stream_frames" and isinstance(c["result"], list)
        )
        assert camera["max_rms_dn"] < 1
        if live["passed"]:
            assert all(c["admitted"] for c in mech["contacts"])
            assert live["answer"]["outcome"] in ("done", "exposure_limited")
    elif passed:
        assert (
            len(live["arm_moves"]) == 40
            and exposures == 184
            and camera["positions"] == 72
        )
        assert camera["max_rms_dn"] < 1 and all(r["admitted"] for r in mech["contacts"])
        assert {c["station"] for c in mech["contacts"]} == set(
            live["station_angles_deg"]
        )
    else:
        assert not h["accepted"] and live["answer"]["outcome"] == "unresolved"
        last_read = [c["result"] for c in live["calls"] if c["name"] == "read_dials"][
            -1
        ]
        assert last_read == live["final_dials"]
        turns = [c for c in live["calls"] if c["name"] == "turn_knob"]
        assert "error" in turns[-1]["result"]
        final = dict.fromkeys(live["final_dials"], 0.0)
        for previous in turns[:-1]:
            final[previous["args"]["knob"]] = previous["result"]["dial_deg"]
        assert final == last_read
    result = dict(
        case=case,
        outcome=live["answer"]["outcome"],
        stop_reason=live["fault"],
        motion_samples=ticks,
        takeup_samples=takeup,
        screened_trajectory_seconds=steps * DT,
        admitted_trajectory_seconds=admitted_steps * DT,
        takeup_segments=preloads,
        modeled_takeup_seconds=(takeup - preloads) * DT,
        peak_drive_command_nm=max(mech["simulated_torque_peak_nm"]),
        peak_guide_loaded_drive_nm=max(
            (
                max(c["loaded_motor_peak_nm"])
                for c in mech["contacts"]
                if "loaded_motor_peak_nm" in c
            ),
            default=None,
        ),
        peak_movement_on_takeup_deg=peak_takeup_shift,
        fitted_flanks=[
            dict(axis=axis, branch=branch, bounds_deg=bounds)
            for (branch, axis), bounds in sorted(intervals.items())
        ],
        model_decisions=len(ids),
        matched_moving_exposures=exposures,
        source_crop_pixels=camera["source_pixels"],
        worst_image_wrist_difference_deg=float(image_error),
        largest_settled_joint_error_deg=largest_endpoint,
        science_error_um=live.get("specimen_check", {}).get("error_um"),
        max_loaded_socket_error_mm=max(
            (r.get("max_lateral_mm", 0) for r in mech["contacts"]), default=None
        ),
        data_sha256={
            n: digest(folder / n)
            for n in ("result.json", "mechanics.json", "replay.json")
        },
    )
    if case == "retained-engagement":
        (insertion,) = [r for r in live["arm_moves"] if r["phase"] == "insert stage_x"]
        (receipt,) = [
            h
            for h in model["history"]
            if h["operation_id"] == insertion["operation_id"]
        ]
        q = np.array(receipt["last_screened_output_deg"])
        count = 360 / 65536
        observed = np.rint(q / count) * count
        point = world_point(
            live["station_angles_deg"]["stage_x"], RADIUS - LENGTH, HEIGHT
        )

        def miss(a):
            direct = layout.frames(a)[1][:3, 3]
            np.testing.assert_allclose(
                direct, replay.state(a).site("tcp").xpos * 1000, atol=1e-7, rtol=0
            )
            return float(np.linalg.norm(direct - point))

        bounds = [
            miss(observed + np.asarray(signs) * count / 2)
            for signs in product((-1, 1), repeat=4)
        ]
        result["dock_witness"] = dict(
            knob="stage_x",
            operation=insertion["operation_id"],
            simulated_deg=q.tolist(),
            reported_deg=observed.tolist(),
            true_center_mm=miss(q),
            reported_center_mm=miss(observed),
            corner_range_mm=[min(bounds), max(bounds)],
        )
        assert miss(q) < 0.05 < miss(observed)
    if drive_duty:
        torque = np.concatenate(effort_segments)
        assert len(torque) == admitted_steps and np.isfinite(torque).all()
        peak = np.maximum(abs(torque).max(axis=0), initial_peaks)
        np.testing.assert_allclose(
            peak, mech["simulated_torque_peak_nm"], atol=1e-7, rtol=0
        )
        squared = np.square(torque)
        duty = dict(
            operation_count=len(live["arm_moves"]),
            segment_count=len(effort_segments),
            sample_interval_s=DT,
            active_trajectory_steps=len(torque),
            active_trajectory_s=len(torque) * DT,
            peak_command_nm=peak.tolist(),
            rms_command_nm=np.sqrt(squared.mean(axis=0)).tolist(),
            squared_command_integral_nm2_s=(squared.sum(axis=0) * DT).tolist(),
            scope="Gravity and nominal arm servo effort during admitted trajectories, including settling. Between-operation dwell, electrical losses and external contact torque excluded.",
            mechanics_sha256=digest(folder / "mechanics.json"),
            reference_sha256=digest(folder / "reference-transport.json"),
        )
        if per_operation_duty:
            operations = []
            for move, start, stop in operation_spans:
                commands = np.concatenate(effort_segments[start:stop])
                operations.append(dict(
                    operation=move["operation_id"], phase=move["phase"],
                    duration_s=len(commands) * DT,
                    integral_nm2_s=(np.square(commands).sum(axis=0) * DT).tolist(),
                ))
            np.testing.assert_allclose(
                np.sum([op["integral_nm2_s"] for op in operations], axis=0),
                duty["squared_command_integral_nm2_s"], rtol=1e-10,
            )
            duty["operations"] = operations
        (root / "drive-duty.json").write_text(json.dumps(duty, indent=2) + "\n")
    (folder / "audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(case, result["outcome"], ticks, exposures, largest_endpoint, flush=True)


def summarize():
    cases = {
        "low": "done",
        "high": "unresolved",
        "calibrated": "done",
        "offset-calibration": "unresolved",
        "encoder-feedback": "unresolved",
        "retained-engagement": "unresolved",
        "paired-feedback": "done",
    }
    decisions = []
    observations = []
    for name, outcome in cases.items():
        directory = DEST / name
        ev = read(directory / "audit.json")
        assert ev["outcome"] == outcome
        for file, h in ev["data_sha256"].items():
            assert digest(directory / file) == h
        live = read(directory / "result.json")
        decisions.extend(t["result_id"] for t in live["trace"])
        observations.append(
            dict(
                case=name,
                outcome=outcome,
                operations=len(live["arm_moves"]),
                model_turns=ev["model_decisions"],
                audit_sha256=digest(directory / "audit.json"),
            )
        )
    assert len(decisions) == len(set(decisions))
    final = read(DEST / "paired-feedback/audit.json")
    assert (
        len(final["fitted_flanks"]) == 8 and final["max_loaded_socket_error_mm"] < 0.25
    )
    sweep = read(DEST / "sweep.json")
    groups = []
    for row in sweep["groups"]:
        entries = row["cases"]
        assert {r["operation"] for r in entries} == {2, 13, 17, 21, 36}
        captures = sum(not r["capture_pass"] for r in entries)
        alignment = sum(r["radial_and_tilt_pass"] is False for r in entries)
        admitted = sum(
            r["radial_and_tilt_pass"] is True and r["capture_pass"] for r in entries
        )
        assert len(entries) == captures + alignment + admitted
        groups.append(
            dict(
                width_arcmin=row["width_arcmin"],
                total=len(entries),
                missed_inlet=captures,
                alignment_refusals=alignment,
                admitted=admitted,
            )
        )
    assert sum(g["total"] for g in groups) == 600
    metrology = read(DEST / "synthetic-fit.json")
    assert (
        metrology["input_sha256"] == digest(DEST / "synthetic-metrology.csv")
        and metrology["holdout_consistent"]
    )
    out = dict(
        cases=observations,
        unique_model_decisions=len(decisions),
        sweep=groups,
        other_evidence={
            n: digest(DEST / n)
            for n in ("sweep.json", "encoder-timing.json", "synthetic-fit.json")
        },
    )
    (DEST / "acceptance.json").write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", nargs="*")
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    assert read(DEST / "sweep.json")["trace_sha256"] == digest(TRACE)
    if not args.case and not args.summary:
        p.error("supply a case or --summary")
    for name in args.case:
        check(name)

    if args.summary:
        summarize()
