"""Trace each issued XY correction to its image-only model input and replay actual angular motion."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
from types import SimpleNamespace

from bead_volume import BeadCamera, CENTER, SCALE
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_visual import render, PROMPT, COARSE_PROMPT, coarse_coordinates
from rack_bead_focus import exposure_limit_evidence, replay

ROOT = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/simulation/13000/visual-transfer"
)


def audit(case, *, root=ROOT):
    folder = root / case
    check(case, root=root, fixed_route=False)
    live = json.loads((folder / "result.json").read_text())
    mech = json.loads((folder / "audit.json").read_text())
    recomputed = replay(folder, live)
    assert recomputed == json.loads((folder / "replay.json").read_text())
    field = live["transmission"]["field"]
    camera = BeadCamera(field=field)
    frames = {
        f["frame_id"]: f
        for row in live["calls"]
        if row["name"] == "stream_frames" and isinstance(row["result"], list)
        for f in row["result"]
    }
    corrections = []
    detector_calls = set()
    if (folder / "detector-sampling.json").exists():
        from joint_mount_chd_detector_audit import check_sampling
        detector_calls = check_sampling(folder, live)
    registered = {}
    if (folder / "lateral-readback.json").exists():
        from joint_mount_chd_lateral_audit import verified_matches, verify_moves
        detector_calls = detector_calls | verify_moves(folder, live)
        registered = verified_matches(folder, live)
    xy_calls = [
        r
        for i, r in enumerate(live["calls"])
        if r["name"] == "turn_knob" and r["args"]["knob"] in ("stage_x", "stage_y") and i not in detector_calls
    ]
    stages = iter(xy_calls)
    if (folder / "site-shutters.json").exists():
        from joint_mount_chd_site_audit import shutter_report
        tracked_references = shutter_report(folder, live)
    elif (folder/"tracked-focus.json").exists():
        from joint_mount_chd_registered_focus import replay_sweeps

        tracked_references = replay_sweeps(folder, live)
    else:
        tracked_references = None
    localizations = []
    trace = live["trace"]
    for i, r in enumerate(trace):
        if "visual_measurement" not in r:
            continue
        fid = r["frame_id"]
        frame = frames[fid]
        raw = (folder / "frames" / (fid + ".png")).read_bytes()
        display = (folder / "visual-inputs" / (fid + ".png")).read_bytes()
        assert sha256(raw).hexdigest() == r["source_sha256"] == frame["sha256"]
        assert (
            render(raw) == display
            and sha256(display).hexdigest() == r["preview_sha256"]
            and r["prompt"] == (COARSE_PROMPT if "native_spot_fit" in r else PROMPT)
        )
        if "native_spot_fit" in r:
            from joint_mount_chd_native_spot import refine

            actual = coarse_coordinates(r["reply"]["message"]["content"])
            assert actual == r["coarse_measurement"]
            assert refine(raw, actual) == (
                r["visual_measurement"],
                r["native_spot_fit"],
            )
        v = r["visual_measurement"]
        record = dict(frame_id=fid, status=v["status"], decision_id=r["result_id"])
        localizations.append(record)
        if fid in registered:
            v = registered[fid]
            record.update(status=v["status"],source="registered donor site checked against three native shutters")
        if "instrument_reading" in r:
            from joint_mount_chd_strip_audit import verify_instrument
            prior = localizations[-2] if len(localizations)>1 else None
            v=verify_instrument(folder,live,r,prior,tracked_references,trace[i+1])
            record.update(status=v["status"],source="three-shutter instrument reading")
        if i + 1 < len(trace) and "strip_reading" in trace[i + 1]:
            from joint_mount_chd_strip_audit import verify_strip
            row = trace[i+1]
            prior = localizations[-2] if len(localizations)>1 else None
            v = verify_strip(folder, live, r, row, prior, tracked_references)
            record.update(status=v["status"], strip_result_id=row["result_id"])
            i += 1
        if i + 1 < len(trace) and "axis" in trace[i + 1]:
            from joint_mount_chd_axis_readout import (
                chart,
                fit_axes,
                replay_focus,
                reproduce_axis,
            )

            axes = trace[i + 1 : i + 3]
            projection_input = raw
            if "tracking_anchor" in axes[0]:
                from joint_mount_chd_registered_spot import window

                calibrated = axes[0].get("calibrated_gain", False)
                assert not calibrated or tracked_references is not None
                assert r["native_spot_fit"]["reason"] in (
                    {"weak or ambiguous peak", "model and native positions differ"}
                    if calibrated
                    else {"weak or ambiguous peak"}
                )
                anchor = axes[0]["tracking_anchor"]
                previous = localizations[-2]
                assert (
                    previous["frame_id"] == anchor["frame_id"]
                    and previous["model_xy"] == anchor["xy"]
                )
                shots = live["transmission"]["exposure_dials"]
                assert shots[anchor["frame_id"]] == anchor["dials"]
                original = (
                    folder / "frames" / (anchor["frame_id"] + ".png")
                ).read_bytes()
                projection_input, tracking = window(
                    raw,
                    original,
                    anchor["xy"],
                    anchor["dials"],
                    shots[fid],
                    calibrated_gain=calibrated,
                )
                assert all(
                    a["tracking_fit"] == tracking and a["tracking_anchor"] == anchor
                    for a in axes
                )
                record["tracking"] = tracking
            else:
                assert (
                    r["native_spot_fit"]["reason"]
                    == "model and native positions differ"
                )
                assert (
                    axes[-1]["focus_reference"]
                    == (
                        replay_focus(live)
                        if tracked_references is None
                        else tracked_references
                    )[fid]
                )
            for axis, row in enumerate(axes):
                img, values = chart(projection_input, axis)
                rebuilt = reproduce_axis(row["reply"], axis, img, values)
                assert all(row[key] == value for key, value in rebuilt.items())
                assert (
                    row["frame_id"] == fid
                    and row["source_sha256"] == r["source_sha256"]
                )
            _, (v, fit) = fit_axes(projection_input, axes)
            assert (
                axes[-1]["confirmed_measurement"] == v
                and axes[-1]["confirmed_fit"] == fit
            )
            record.update(
                status=v["status"], axis_result_ids=[row["result_id"] for row in axes]
            )
            i += 2
        if v["status"] == "hold":
            assert i + 1 == len(trace) and live["answer"]["outcome"] == "unresolved"
            continue
        xy = [v["x"], v["y"]]
        record.update(
            model_xy=xy,
            image_centroid=frame["bead_center_px"],
            error_px=math.dist(xy, frame["bead_center_px"]),
        )
        if i + 1 == len(trace) and live["answer"]["reason"] == "image location disagrees with the marked site":
            from joint_mount_chd_site_audit import verify_lateral_hold
            verify_lateral_hold(folder, live, r, xy)
            continue
        next_decision = trace[i + 1]
        observation = json.loads(
            next_decision["prompt"][next_decision["prompt"].index("{") :]
        )
        assert observation["frame_id"] == fid and observation["center"] == xy
        if "invalid_action" in next_decision:
            assert next_decision["retry"] == "action only" and "action" not in next_decision
            retry = trace[i + 2]
            assert retry["prompt"] == next_decision["prompt"]
            assert retry["choices"] == next_decision["choices"] and retry["required_fields"] == ["action"]
            next_decision = retry
        action = next_decision["action"]
        assert action in next_decision["choices"]
        if action in ("stage_x", "stage_y"):
            row = next(stages)
            axis = ["stage_x", "stage_y"].index(action)
            target = round(
                observation["dials"][action] + (xy[axis] - CENTER) / SCALE[axis], 3
            )
            assert row["args"] == dict(knob=action, target_deg=target)
            corrections.append(
                dict(
                    frame_id=fid,
                    knob=action,
                    target_deg=target,
                    acknowledged="error" not in row["result"],
                )
            )
    assert next(stages, None) is None
    source = json.loads((camera.spec.folder / "source.json").read_text())
    d = live["final_dials"]
    observed = [
        home + s * d[k]
        for home, s, k in zip(
            camera.spec.home, SCALE, ("stage_x", "stage_y", "focus"), strict=True
        )
    ]
    err = [
        float(a - b)
        for a, b in zip(observed, source["reference_center_xyz"], strict=True)
    ]
    assert err == live["specimen_check"]["error_voxels"]
    outcome = live["answer"]["outcome"]
    bounds = None
    if outcome == "exposure_limited":
        bounds = exposure_limit_evidence(
            SimpleNamespace(
                camera_model=camera,
                recorded_frame_angles=live["transmission"]["exposure_dials"],
            ),
            [
                c["result"]
                for c in live["calls"]
                if c["name"] == "stream_frames" and isinstance(c["result"], list)
            ],
            live["answer"]["max_gain_projections"],
        )
        assert bounds == live["exposure_limit_evidence"]
    if outcome in ("done", "exposure_limited"):
        from rack_bead_focus import grade

        rig = SimpleNamespace(camera_model=camera, dials=lambda: live["final_dials"],
                              recorded_frame_angles=live["transmission"]["exposure_dials"])
        bursts = [c["result"] for c in live["calls"] if c["name"] == "stream_frames" and isinstance(c["result"], list)]
        recomputed_grade = grade(dict(live), rig, bursts)
        assert bool(recomputed_grade and all(r["admitted"] for r in json.loads((folder/"mechanics.json").read_bytes())["contacts"])) == live["passed"]
    if live["passed"]:
        assert math.hypot(*err[:2]) <= 1.5 and abs(err[2]) <= 1.25
        burst = [c["result"] for c in live["calls"] if c["name"] == "stream_frames"][-1]
        assert all(
            math.dist(f["bead_center_px"], (CENTER, CENTER)) <= 1.5 for f in burst
        )
        assert burst[-1]["frame_id"] == live["answer"]["frame_id"]
        if outcome == "done":
            assert all(2200 <= f["peak_dn"] <= 3100 for f in burst)
        else:
            assert bounds is not None
    summary = dict(
        case=case,
        field=field,
        source_volume_sha256=camera.spec.sha,
        source_stack_sha256=source["stack_sha256"],
        model=live["model"],
        outcome=live["answer"]["outcome"],
        passed=live["passed"],
        reason=live["answer"]["reason"],
        final_xy_error_px=math.hypot(*err[:2]),
        final_z_error_sections=abs(err[2]),
        final_peak_dn=frames[live["answer"]["frame_id"]]["peak_dn"],
        source_signal_ceiling_dn=float(camera.volume.max()) * 2 ** (65 / 50) / 10,
        exposure_limit_evidence=bounds,
        modeled_motion_seconds=mech["admitted_trajectory_seconds"],
        focus_samples_by_stage={
            key: sum(s["stage"] == key for s in live["answer"]["focus_samples"])
            for key in sorted({s["stage"] for s in live["answer"]["focus_samples"]})
        },
        action_decisions=sum("choices" in row for row in trace),
        visual_observations=localizations,
        image_derived_corrections=corrections,
        leased_operations=len(live["arm_moves"]),
        frames=len(recomputed["frames"]),
        moving_exposures=recomputed["during_motion"],
        max_replay_rms_dn=recomputed["max_rms_dn"],
        screened_motion_samples=mech["motion_samples"],
        max_loaded_socket_error_mm=mech["max_loaded_socket_error_mm"],
        mechanical_audit_sha256=sha256(
            (folder / "audit.json").read_bytes()
        ).hexdigest(),
    )
    (folder / "visual-audit.json").write_text(json.dumps(summary, indent=2) + "\n")


def summarize():
    cases = [
        "liu-row-8-initial",
        "liu-row-8-local",
        "zeiss-lls7-initial",
        "zeiss-lls7-local",
        "liu-row-17-limit",
    ]
    challenge = json.loads((ROOT / "blind-challenge/challenge.json").read_text())
    assert challenge["passed"] and len(challenge["cases"]) == 4
    ids = [c["result_id"] for c in challenge["cases"]]
    sources = [ROOT / "blind-challenge/challenge.json", ROOT / "visual-review.pdf"]
    totals = dict(
        leased_operations=0, frames=0, moving_exposures=0, screened_motion_samples=0
    )
    rows = []
    for case in cases:
        path = ROOT / case
        r = json.loads((path / "visual-audit.json").read_text())
        live = json.loads((path / "result.json").read_text())
        assert r["passed"] and live["installation_evidence"]["admitted"]
        assert len(r["image_derived_corrections"]) == 2 and {
            x["knob"] for x in r["image_derived_corrections"]
        } == {"stage_x", "stage_y"}
        assert all(x["acknowledged"] for x in r["image_derived_corrections"])
        expected = "exposure_limited" if case == "liu-row-17-limit" else "done"
        assert r["outcome"] == expected
        ids.extend(t["result_id"] for t in live["trace"])
        for k in totals:
            totals[k] += r[k]
        rows.append(
            dict(
                case=case,
                outcome=r["outcome"],
                xy_error_px=r["final_xy_error_px"],
                z_error_sections=r["final_z_error_sections"],
            )
        )
        sources.extend(
            path / f
            for f in (
                "result.json",
                "mechanics.json",
                "replay.json",
                "audit.json",
                "visual-audit.json",
            )
        )
    assert len(ids) == len(set(ids))
    result = dict(
        physical_hardware_tested=False,
        real_model_sessions=len(ids),
        **totals,
        cases=rows,
        artifact_sha256={
            str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
            for p in sources
        }
    )
    (ROOT / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", nargs="*")
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    if not args.case and not args.summary:
        p.error("provide a case or --summary")
    for case in args.case:
        audit(case)
    if args.summary:
        summarize()
