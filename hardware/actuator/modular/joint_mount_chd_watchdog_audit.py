"""Audit the final clock guard from logic state, routed board, model and HMS receipt."""

import json
from pathlib import Path

import numpy as np

from joint_mount_chd_engaged_stop import FOLDER
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_watchdog_trial import LIVE, WD, settings


def read(file):
    return json.loads(file.read_bytes())


def run():
    parent = WD.parent
    pcb = parent / "electronics"
    bits = read(WD / "logic-trials.json")
    first = read(parent / "logic-trials.json")
    previous = read(parent / "revised/logic-trials.json")
    assert all(
        x in ("SB_DFFER", "SB_DFFR") for x in bits["permit_registers"].values()
    ) and set(bits["permit_registers"]) == {"main_permit", "monitor_permit"}
    # Registering the outputs removed combinational state decoding. Replaying the
    # same edge vectors on the two builds must retain the observable transitions.
    for x, y in zip(bits["trials"], previous["trials"], strict=True):
        assert x == y

    def weak_time(rows):
        return max(
            r["last_witness_to_stop_ms"] for r in rows if 1 <= r["scenario"] <= 5
        )

    assert weak_time(first["trials"]) > 20 >= weak_time(bits["trials"])
    assert digest(WD / "timing.json") == bits["timing_sha256"]
    assert digest(WD / "watchdog.bin") == bits["bitstream_sha256"]
    circuit = read(pcb / "electrical.json")
    fit = read(pcb / "board-fit.json")
    assert (
        circuit["netlist_sha256"] == digest(pcb / "fab/netlist.xml")
        and circuit["pins_checked"] == 66
    )
    assert circuit["deck_sha256"] == digest(
        Path(__file__).resolve().parent / "workcell/fieldbus/chd_watchdog/timer.cir"
    )
    assert (
        fit["component_pairs_checked"] == 231
        and len(fit["bounds_mm"]) == 23
        and not fit["component_overlaps_mm3"]
    )
    t = [
        r["stop_ms_after_last_clock_edge"]
        for r in circuit["runs"]
        if not r["maintenance_clear"]
    ]
    assert 3 < min(t) < max(t) < 7
    original = read(FOLDER / "signed-bead/result.json")
    layout = CandidateLayout.read(FOLDER / "layout.json")
    cad = read(WD / "socket-step.json")
    for name, h in cad["manufacturing_sha256"].items():
        assert (
            digest(
                Path(__file__).resolve().parent
                / "workcell/direct_access/mechanical"
                / name
            )
            == h
        )
    results = []
    ids = set()
    for case, scenario in LIVE.items():
        source = WD / case / "result.json"
        r = read(source)
        cfg = settings(scenario)
        sim = r["integration"]["result"]
        op = r["operation"]
        receipt = r["stop"]
        healthy = case != "timer-omitted"
        assert (
            r["case"] == case
            and r["assembly"] == original["assembly"] == layout.identity
        )
        assert (
            r["enrollment"]
            == original["installation_evidence"]["multi_camera_scanner"]["enrollment"]
        )
        assert r["source_operation"] in {
            a["operation_id"]
            for a in original["arm_moves"]
            if a["phase"] == "insert focus"
        }
        assert sim["settings"] == dict(knob="focus", **cfg)
        assert cfg["stop_delay_ms"] == sim["effective_delay_ms"]
        assert (
            round(r["trigger_fraction"], 4) >= 0.885 and r["trigger_fraction"] < 0.935
        )
        assert sim["powered_rest"] == r["verified_powered_hold"] == healthy
        assert receipt["outcome"] == ("confirmed" if healthy else "failed")
        assert op["state"] == ("canceled" if healthy else "failed")
        assert op["leaseId"] in receipt["revokedLeases"]
        assert (
            op["operationId"]
            in receipt["cancelRequestedOperations"] + receipt["canceledOperations"]
        )
        np.testing.assert_array_equal(r["reported_deg"], sim["final_position_deg"])
        if healthy:
            assert max(sim["encoder_count_span"]) <= 1 and r["phase"] == "settled"
        else:
            assert r["retry"]["effect"] == "none" and sim["phase_failure"][
                "violations"
            ] == ["socket_floor"]
        assert len(r["trace"]) == 2 and r["decision"] == (
            "record powered hold" if healthy else "require reconciliation"
        )
        for turn in r["trace"]:
            assert (
                turn["resolved_models"] == ["claude-sonnet-5-5"]
                and turn["action"]
                in turn["response_schema"]["properties"]["action"]["enum"]
            )
            ids.add(turn["result_id"])
        solids = [c for c in cad["observations"] if c["case"] == case]
        assert {x["end_float_mm"] for x in solids} == {-0.15, 0, 0.15}
        inter = max(x["intersection_mm3"] for x in solids)
        if healthy:
            assert inter < 1e-6
        results.append(
            dict(
                case=case,
                delay_ms=cfg["stop_delay_ms"],
                stop=receipt["outcome"],
                decision=r["decision"],
                floor_mm=sim["min_floor_margin_mm"],
                failure=sim["phase_failure"],
                min_step_distance_mm=min(x["minimum_distance_mm"] for x in solids),
                max_intersection_mm3=inter,
                source_sha256=digest(source),
            )
        )
    assert len(ids) == 6
    sweep = read(WD / "plant-replay.json")
    assert len(sweep["cases"]) == 25
    assert sweep["source_trace_sha256"] == digest(
        FOLDER.parent.parent / "foundation/motion-load-traces.npz"
    )
    for g in sweep["cases"]:
        assert all(
            g["delay_ms"] == settings(n)["stop_delay_ms"] for n in g["scenarios"]
        )
        assert g["settled"] == (11 not in g["scenarios"])
    assert {g["operation"] for g in sweep["cases"]} == {2, 13, 17, 21, 36}
    out = dict(
        current_logic_trials=len(bits["trials"]),
        source_timeout_max_ms=weak_time(bits["trials"]),
        original_timeout_max_ms=weak_time(first["trials"]),
        circuit_width_ms=[min(t), max(t)],
        live=results,
        checks_sha256={
            p.name: digest(p)
            for p in (
                WD / "plant-replay.json",
                WD / "logic-trials.json",
                WD / "socket-step.json",
                pcb / "board-fit.json",
                pcb / "electrical.json",
                pcb / "clock-guard.step",
                pcb / "clock-guard.blend",
                pcb / "clock-guard.kicad_pcb",
                pcb / "clock-guard.kicad_sch",
            )
        },
    )
    (WD / "acceptance.json").write_text(json.dumps(out, indent=2) + "\n")
    print(
        "verified",
        len(bits["trials"]),
        "logic trials,",
        len(sweep["cases"]),
        "plant replays and",
        len(results),
        "live sessions",
    )


if __name__ == "__main__":
    run()
