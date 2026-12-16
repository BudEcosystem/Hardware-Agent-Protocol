"""Reconcile stop receipts, STEP intersections, host timestamps and loaded socket motion."""

from math import ceil
import json

import numpy as np

from joint_mount_chd_command_age_probe import SOURCE
from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import DEST, FOLDER
from joint_mount_chd_foundation_dynamics import FOLDER as FOUNDATION, RUN
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_stop_feedback import powered_run
from joint_mount_chd_trial import candidate_rack, foundation_matrices
from kit import ROOT


def read(path):
    return json.loads(path.read_bytes())


def run():
    grid = read(DEST / "delay-window.json")
    host = read(DEST / "host-receiver.json")
    cad = read(DEST / "relay-step-fit.json")
    assert host["source_sha256"] == digest(SOURCE)
    for file, sha in cad["manufacturing_sha256"].items():
        assert sha == digest(ROOT / "workcell/direct_access/mechanical" / file)
    layout = CandidateLayout.read(FOLDER / "layout.json")
    assert grid["assembly"] == layout.identity
    assert grid["episode_sha256"] == digest(RUN / "result.json")
    assert grid["traces_sha256"] == digest(FOUNDATION / "motion-load-traces.npz")
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    mount = foundation_matrices()
    reg = HomeRegistration(layout, mount)
    ids = set()
    live = []
    for accepted, name in enumerate(("relay-receive-timer", "relay-origin-timer")):
        file = DEST / name / "result.json"
        r = read(file)
        sim = r["integration"]["result"]
        assert (
            r["assembly"] == layout.identity
            and bool(accepted) == sim["powered_rest"] == r["verified_powered_hold"]
        )
        assert r["stop"]["outcome"] == ("confirmed" if accepted else "failed")
        assert r["operation"]["state"] == ("canceled" if accepted else "failed")
        assert r["operation"]["leaseId"] in r["stop"]["revokedLeases"]
        assert (
            r["operation"]["operationId"]
            in r["stop"]["cancelRequestedOperations"] + r["stop"]["canceledOperations"]
        )
        assert r["decision"] == (
            "record powered hold" if accepted else "require reconciliation"
        )
        if not accepted:
            assert r["retry"]["state"] == "failed" and r["retry"]["effect"] == "none"
        np.testing.assert_array_equal(r["reported_deg"], sim["final_position_deg"])
        expected_delay = 20 if accepted else 600
        assert sim["command_clock"]["time_ms"] == expected_delay
        until = (
            sim["phase_failure"]["time_s"]
            if sim["phase_failure"]
            else sim["observed_until_s"]
        )
        frames = [
            f for f in sim["command_clock"]["events"] if f["clock_ms"] <= until * 1000
        ]
        for i, frame in enumerate(frames, 1):
            assert (
                frame["accepted"]
                and frame["clock_ms"] == 4 * i
                and frame["arrival_ms"] == 4 * i - 1
                and frame["sequence"] == i
            )
            if accepted:
                assert frame["origin_ms"] == 0 and frame["retained_deadline_ms"] == 20
        assert len(r["trace"]) == 2
        for decision in r["trace"]:
            assert decision["provider"] == "claude-code" and decision[
                "resolved_models"
            ] == ["claude-sonnet-5-5"]
            ids.add(decision["result_id"])
        solid = [x for x in cad["observations"] if x["case"] == name]
        assert {r["end_float_mm"] for r in solid} == {-0.15, 0, 0.15}
        overlap = max(x["intersection_mm3"] for x in solid)
        assert (overlap > 1e-6) == (not accepted)
        live.append(
            dict(
                case=name,
                source_sha256=digest(file),
                stop=sim["command_clock"]["cause"],
                scheduled_or_effective_delay_ms=expected_delay,
                processed_frames_through_last_state=len(frames),
                last_observed_ms=1000 * sim["observed_until_s"],
                max_step_overlap_mm3=overlap,
                minimum_step_clearance_mm=min(x["minimum_distance_mm"] for x in solid),
            )
        )
    assert len(ids) == 4

    # Apply each observed host stop latency to the next available modeled drive edge.
    delays = {}
    for line in host["runs"]:
        age = (line["stop_ns"] - line["start_ns"]) / 1e6
        assert age == line["elapsed_ms"]
        if line["case"] != "valid renewal":
            assert (
                line["deadline_ns"] == line["start_ns"] + 20_000_000 <= line["stop_ns"]
            )
        if line["case"] == "receiver suspended":
            assert line["suspended_at_ns"] < line["deadline_ns"] < line["resumed_at_ns"]
        delays.setdefault(4 * ceil(age / 4), set()).add(line["case"])
    coupled = []
    for case in grid["cases"]:
        name = case["knob"]
        arm.arbor_roll[name] = case["arbor_deg"]
        safe, fault = case["loaded_edge_ms"]
        assert fault == safe + 4
        for edge in [safe, fault]:
            corners = [r for r in case["drive_replays"] if r["delay_ms"] == edge]
            assert {r["step_ms"] for r in corners} == {1, 2}
            assert all(
                r["settled"] == (edge == safe) and (r["floor_mm"] > 0) == r["settled"]
                for r in corners
            )
            key = f"operation-{case['operation']}-delay-{edge}"
            solid = [r for r in cad["observations"] if r["case"] == key]
            assert {r["end_float_mm"] for r in solid} == {-0.15, 0, 0.15}
            if edge == safe:
                assert max(r["intersection_mm3"] for r in solid) < 1e-6
        for delay, cases in sorted(delays.items()):
            r = powered_run(
                arm,
                case["start_deg"],
                case["velocity_deg_s"],
                dict(knob=name, local_expiry_ms=None, stop_delay_ms=delay),
                step_s=0.001,
                foundation=mount,
                registration=reg,
            )
            assert bool(r["powered_rest"]) == (delay <= safe)
            coupled.append(
                dict(
                    knob=name,
                    operation=case["operation"],
                    host_cases=sorted(cases),
                    delay_ms=delay,
                    powered_rest=r["powered_rest"],
                    failure=r["phase_failure"],
                    floor_mm=r["min_floor_margin_mm"],
                    lateral_mm=r["peak_lateral_mm"],
                )
            )
    files = ["host-receiver.json", "delay-window.json", "relay-step-fit.json"]
    report = dict(
        source_sha256={f: digest(DEST / f) for f in files},
        live=live,
        host_trials=len(host["runs"]),
        unique_host_to_plant_delays_ms=sorted(delays),
        coupled=coupled,
    )
    (DEST / "relay-acceptance.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        "verified",
        len(live),
        "live episodes and",
        len(coupled),
        "measured-time plant replays",
    )


if __name__ == "__main__":
    run()
