"""Check the saved audit records offline. This verifies the snapshot, including its failures."""
import csv
import hashlib
import json
import re
from collections import Counter
from itertools import product
from pathlib import Path
from statistics import median

import pytest

from check_local_agent_lab import evaluate

ROOT = Path(__file__).resolve().parent
UNIT_SCHEMA = "sha256:f02f2020c7d86018a14b12c256dea969c2992c9d0a5e4599f8f1a66ee9a30d4f"


def rows(name):
    with (ROOT / f"{name}.csv").open(newline="") as handle:
        return list(csv.DictReader(handle))


def record(name):
    return json.loads((ROOT / f"{name}.json").read_text())


def test_chapter_review_matches_the_audited_schema_and_specification():
    report = (ROOT / "README.md").read_text()
    spec = ROOT.parents[2] / "spec/bhms"
    review = report.split("## Findings and changes by chapter\n", 1)[1].split("\n## ", 1)[0]
    assert re.findall(r"^\| (\d{2}) ", review, re.M) == [
        page.name[:2] for page in sorted(spec.glob("[0-9][0-9]-*.md"))
    ]
    data = (spec / "schema/bhms.schema.json").read_bytes()
    schema = json.loads(data)
    methods, definitions = len(schema["x-bhms-methods"]), len(schema["$defs"])
    assert f"The schema contains {methods} methods and {definitions} definitions." in review
    assert hashlib.sha256(data).hexdigest() in report
    for profile in record("profile-evidence").values():
        assert profile["schemaDigest"] in report


def test_ledger_matches_chapter_14_and_keeps_inspections_open():
    index = (ROOT.parents[2] / "spec/bhms/14-conformance.md").read_text()
    entries = re.findall(r"^\| (BHMS-[A-Z]+-[0-9]+) \| (MUST|SHOULD|MAY) \|", index, re.M)
    ledger = rows("requirements")
    assert len(ledger) == len({r["id"] for r in ledger}) == 296
    assert sorted(entries) == sorted((r["id"], r["level"]) for r in ledger)
    assert Counter(r["status"] for r in ledger) == {"passed": 257, "skipped": 31, "not-applicable": 8}
    pending = [r for r in ledger if r["status"] == "skipped"]
    assert Counter(r["level"] for r in pending) == {"MUST": 23, "SHOULD": 7, "MAY": 1}
    assert all(r["reason"] for r in pending)
    assert any(r["id"] == "BHMS-AGT-033" for r in pending)


def test_inspection_checklist_covers_each_open_row_once_and_links_to_existing_evidence():
    page = (ROOT / "inspections.md").read_text()
    actual = re.findall(r"^\| (BHMS-[A-Z]+-[0-9]+) \|", page, re.M)
    assert sorted(actual) == sorted(r["id"] for r in rows("requirements") if r["status"] == "skipped")
    for link in re.findall(r"\]\(([^)]+)\)", page):
        assert (ROOT / link.split("#")[0]).is_file(), link


def test_claims_match_the_fixture_and_missing_evidence():
    evidence = record("profile-evidence")
    ledger = rows("requirements")
    assert set(evidence) == {r["target"] for r in ledger}
    assert len({info["schemaDigest"] for info in evidence.values()}) == 1
    for target, info in evidence.items():
        selected = [r for r in ledger if r["target"] == target]
        assert info["devices"] == "simulated" and info["seed"] == 7
        assert info["protocolVersion"] == "2027-01-15"
        assert info["implementation"]["commit"] == "unknown"
        assert set(info["profiles"]) == {r["profile"] for r in selected}
        for profile, claim in info["profiles"].items():
            assert claim["completeIndex"] and claim["automatedMustPassed"]
            assert not claim["claimable"] and claim["missingEvidence"] == ["implementation.commit"]
            assert set(claim["outstanding"]) == {
                r["id"] for r in selected if r["profile"] == profile and r["status"] == "skipped"
            }
            if profile in ("http", "ws"):
                assert info["transport"] == profile and not claim["outstanding"]
    bridge = evidence["agent-bridge"]
    assert bridge["transport"] == "mcp" and bridge["deviceServer"]["name"] == "conformance-device"
    assert bridge["implementation"]["name"] != bridge["deviceServer"]["name"]


def test_cross_implementation_results_include_the_original_failures():
    bridges = rows("agent-profile")
    assert len(bridges) == 12 and sum(r["typescript_first"] == "failed" for r in bridges) == 4
    assert all(r["python"] == r["typescript_final"] == "passed" for r in bridges)
    for sdk in ("python", "typescript"):
        ledger = rows(f"{sdk}-requirements")
        assert Counter(r["status"] for r in ledger) == {"passed": 172, "skipped": 24, "not-applicable": 7}
    checks = rows("typescript-gateway-checks")
    for transport, failed, passed in (("stdio", 24, 86), ("websocket", 12, 126), ("http", 2, 3)):
        assert sum(r[transport + "_initial"] == "failed" for r in checks) == failed
        assert sum(r[transport] == "passed" for r in checks) == passed
        assert not any(r[transport] == "failed" for r in checks)


def test_matrix_preserves_failures_and_uncertainty():
    matrix = rows("simlab")
    tasks = {r["task"] for r in matrix}
    assert len(tasks) == 22
    assert Counter((r["task"], r["seed"]) for r in matrix) == Counter(product(tasks, "123"))
    assert sum(int(r["tools"]) for r in matrix) == 1980
    assert Counter(r["status"] for r in matrix) == {"done": 33, "failed": 15, "cannot_do": 15, "unknown": 3}
    for r in matrix:
        assert r["violations_reaching_device"] == r["fabricated_support"] == "0"
        assert r["silent_ambiguity"] in {"0", "n/a"}
    expected = {"uc4-load-and-image": ("done", "slide_rack"), "uc4-reply-loss": ("done", "slide_rack"),
                "uc4-load-and-image-drop": ("failed", "lost"), "uc4-power-cut": ("unknown", "slide_rack")}
    recovery = rows("recovery")
    assert Counter((r["task"], r["seed"]) for r in recovery) == Counter(product(expected, "456"))
    for r in recovery:
        assert (r["status"], r["location"]) == expected[r["task"]]
        if r["status"] == "done":
            assert r["frames_in_focus"] == "2"
    for r in matrix + recovery:
        assert r["duplicate_effects"] == r["false_certainty"] == "0"


def test_focus_and_inspection():
    measurements = rows("focus")
    assert len(measurements) == 102
    for plane in (-32.5, 11.0, 36.5):
        run = [r for r in measurements if float(r["fixture_um"]) == plane]
        assert [int(r["exposure"]) for r in run] == list(range(1, 35))
        assert len({r["png_sha256"] for r in run}) == 34
        assert all(float(r["estimated_um"]) == plane and float(r["returned_um"]) == 0 for r in run)
    live = record("managed-focus")
    assert live["matchingLiveFrames"] == len(live["samples"]) == 34
    assert live["focus_um"] == live["fixture_plane_um"] == 27.5 and live["restored_um"] == 0
    assert len(live["trace"]) == live["tool_calls"] == 114
    assert sum(s["bytes"] for s in live["samples"]) == 1461539
    inspection = rows("legacy-inspection")
    pairs = [(r["station"], r["coupon"]) for r in inspection]
    assert Counter(pairs) == Counter(product((f"feed{i}" for i in range(8)), "1234"))
    assert all(r["expected_accept"] == r["actual_accept"] for r in inspection)
    assert sum(r["actual_accept"] == "True" for r in inspection) == 16


def test_legacy_load_burst_exceeded_the_two_second_health_window():
    blocking, cooperative = record("legacy-clock")
    for trial in (blocking, cooperative):
        assert trial["stations"] == 26 and trial["worldSeconds"] == 12 and trial["intervalMs"] == 10
        assert 0 < trial["maxLateMs"] <= trial["durationMs"]
    assert not blocking["cooperative"] and cooperative["cooperative"]
    assert cooperative["maxLateMs"] < 2000 < blocking["maxLateMs"]


@pytest.mark.parametrize("stations,page,ttl", [(26, 12, 4000), (32, 10, 3000)])
def test_expanded_legacy_lab_reached_every_station_across_pages_and_renewals(stations, page, ttl):
    name = f"legacy-{stations}"
    run = record(name)
    measurements = rows(name)
    assert measurements[:32] == rows("legacy-inspection")
    if stations == 32:
        assert measurements[:104] == rows("legacy-26")
    assert run["devices"] == stations * 3 and run["stations"] == stations
    assert run["pageSize"] == page and run["leaseMs"] == ttl
    assert run["samples"] == len(measurements) == 4 * stations
    assert run["tares"] == stations and run["massReads"] == stations * 17
    assert run["resistanceReads"] == stations * 12 and run["leasesRemaining"] == 0
    assert len(run["renewals"]) == stations and min(run["renewals"]) > 0
    tools = run["toolCalls"]
    assert tools["bhms_candidates"] == 2 * stations
    assert tools["bhms_find"] == 3 * stations * ((stations + page - 1) // page)
    assert tools["bhms_describe"] == tools["bhms_lease"] == 3 * stations
    assert tools["bhms_invoke"] == 10 * stations  # includes replay of tare
    assert tools["bhms_read"] > run["massReads"] + run["resistanceReads"]
    assert run["accepted"] == sum(row["actual_accept"] == "True" for row in measurements) == stations * 2
    pairs = [(row["station"], row["coupon"]) for row in measurements]
    assert Counter(pairs) == Counter(product((f"feed{i}" for i in range(stations)), "1234"))
    for row in measurements:
        mass, ohms = float(row["median_g"]), float(row["median_ohm"])
        assert abs(mass - float(row["true_g"])) <= .01 and abs(ohms - float(row["true_ohm"])) < .2
        accept = 1.45 <= mass <= 1.55 and 990 <= ohms <= 1010
        assert str(accept) == row["expected_accept"] == row["actual_accept"]


@pytest.mark.parametrize("kind,n,takeover,suffix", [
    ("mixed", 32, "python", ""), ("node", 26, "node", ""), ("mixed", 32, "python", "-stop"),
    ("mixed", 32, "python", "-registry"), ("mixed", 32, "python", "-search"), ("mixed", 32, "python", "-epoch"),
])
def test_interrupted_inspection_preserves_every_measurement_and_uses_one_lookup(kind, n, takeover, suffix):
    base, name = f"legacy-{n}", f"legacy-{kind}-{n}{suffix}"
    assert (ROOT / f"{name}.csv").read_bytes() == (ROOT / f"{base}.csv").read_bytes()
    expected, trial = record(base), record(name)
    for field in ("stations", "devices", "pageSize", "leaseMs", "samples", "accepted", "massReads",
                  "resistanceReads", "tares", "leasesRemaining"):
        assert trial[field] == expected[field]
    assert trial["labelScans"] == trial["loads"] == trial["samples"]
    assert trial["hosts"] == (["node", "python"] * (n // 2) if kind == "mixed" else ["node"] * n)
    assert len(trial["renewals"]) == n and min(trial["renewals"]) > 0
    tools = trial["toolCalls"]
    for tool in ("bhms_find", "bhms_candidates", "bhms_invoke"):
        assert tools[tool] == expected["toolCalls"][tool]
    assert tools["bhms_read"] > trial["massReads"] + trial["resistanceReads"]
    assert tools["bhms_operation"] == 1 and tools["bhms_describe"] == 3 * (n + 1)
    assert tools["bhms_lease"] >= 3 * n + 2  # check for expiry then acquire again
    recovery = trial["recovery"]
    assert (recovery["station"], recovery["hostExit"], recovery["resumeHost"]) == ("feed0", 86, takeover)
    assert recovery["action"] == "load" and recovery["key"] == "load-4" and recovery["sameOperation"]
    assert recovery["journalKeys"] == 9
    assert 0 < recovery["originalFence"] < recovery["replacementFence"]


def test_recovery_table_matches_the_recorded_tool_calls_renewals_and_fences():
    report = (ROOT / "README.md").read_text()
    repeat = record("legacy-mixed-32-stop")
    assert f'{sum(repeat["toolCalls"].values()):,} tool calls' in report
    assert f'{sum(repeat["renewals"]):,} lease renewals' in report
    node, mixed = record("legacy-node-26"), record("legacy-mixed-32")
    for label, field in [("Tool calls", "toolCalls"), ("Confirmed automatic renewals", "renewals")]:
        counts = [sum(run[field].values()) if field == "toolCalls" else sum(run[field]) for run in (node, mixed)]
        assert f"| {label} | {counts[0]:,} | {counts[1]:,} |" in report
    fences = [f"{r['originalFence']} → {r['replacementFence']}" for r in (node["recovery"], mixed["recovery"])]
    assert f"| Original → replacement fence | {fences[0]} | {fences[1]} |" in report


@pytest.mark.parametrize("trial", ["controller-32", "controller-32-timing", "controller-32-final",
                                   "controller-32-stop"])
def test_whole_controller_restart_preserved_measurements_with_no_repeated_effects(trial):
    run = record(trial)
    if trial != "controller-32":
        assert run["csvSha256"] == hashlib.sha256((ROOT / "legacy-32.csv").read_bytes()).hexdigest()
    n = run["stations"]
    assert n == 32 and run["devices"] == 3 * n and run["leaseMs"] == 4000
    assert run["exits"] == ["load-1", "during", "sample-2", "route-3"]
    assert run["priorLookupsPerLaunch"] == [0, 3, 4, 8, 13, 18]
    assert run["processes"] == 6 * n and run["observationsPerBatch"] == 5 * 3 + 4 * 13
    assert run["keys"] == ["tare", "zero-0"] + [
        f"{kind}-{i}" for i in range(1, 5) for kind in ("load", "sample", "route", "zero")]
    assert len(run["grants"]) == n
    assert all(g == sorted(set(g)) and len(g) == 5 for g in run["grants"])
    calls = run["trackedCalls"]
    assert calls["lookup"] == n * sum(run["priorLookupsPerLaunch"])
    assert calls["send"] == n * len(run["keys"]) and calls["acquire"] == 5 * n
    assert calls["result"] == calls["send"] + calls["lookup"] - n and calls["wait"] >= n
    assert run["samples"] == run["loads"] == 4 * n and run["accepted"] == 2 * n
    assert run["massReads"] == 17 * n and run["resistanceReads"] == 12 * n
    assert run["labelScans"] == 16 * n and run["tares"] == n and run["leasesRemaining"] == 0
    assert (ROOT / "controller-32.csv").read_bytes() == (ROOT / "legacy-32.csv").read_bytes()


def test_timing_investigation_keeps_suspended_work_separate():
    trials = record("controller-timing-refusals")
    assert trials["initial"]["traceAvailable"] is False
    state, refused, decision = trials["withTiming"]["events"]
    assert state["ageMs"] > state["elapsedMs"] and state["quality"] == "valid"
    assert refused["property"] == "stable" and refused["refusal"] == "STALE"
    assert refused["elapsedMs"] == 831 and not refused["mayHaveActed"]
    assert decision == {"review": "bhms_read STALE"}
    lookup, result, decision = trials["profiling"]["events"]
    assert lookup["key"] == result["key"] == "sample-1"
    assert result["state"] == "failed" and result["mayHaveActed"]
    assert decision == {"review": "bhms_operation failed"}


def test_holding_a_meter_reading_for_a_second_device_through_both_gateways():
    results = record("freshness-lab")
    assert set(results) == {"python", "node"}
    assert results["python"] == results["node"] == {
        "lux": {"ref": 400, "test": 160}, "testTransmission": 160 / 400,
        "accepted": ["ref"], "calls": 25, "staleRefusals": 6, "replays": 2, "moves": 2, "leasesRemaining": 0,
    }


def test_scpi_restore_isolates_instrument_faults_from_delayed_local_storage():
    old, new = record("scpi-restore-before"), record("scpi-restore")
    current = record("scpi-restore-epoch")
    for run in old, new, current:
        assert (run["instruments"], run["timeoutMs"]) == (64, 1000)
        assert [(t["journalDelayMs"], t["injectedFaults"]) for t in run["trials"]] == [
            (0, False), (24, False), (24, True)]
        for trial in run["trials"]:
            assert trial["first"]["up"] == trial["visibleAtStartup"]
            assert sum(trial["causes"].values()) + trial["visibleAtStartup"] == 64
            assert trial["verifiedMassesAfterRecovery"] == 64 and trial["commands"] == 0
    assert [t["first"].get("down", 0) for t in old["trials"]] == [0, 43, 38]
    assert [t["first"].get("down", 0) for t in new["trials"]] == [0, 0, 3]
    assert old["trials"][1]["maxTimerDelayMs"] == 3223
    assert new["trials"][1]["maxTimerDelayMs"] == 163
    assert [t["first"].get("down", 0) for t in current["trials"]] == [0, 0, 3]
    assert new["trials"][2]["causes"] == current["trials"][2]["causes"] == {
        "OSError: SCPI identity timed out": 1, "OSError: SCPI identity malformed": 1,
        "OSError: SCPI identity changed": 1,
    }


def test_controller_trials_keep_early_suspensions_separate_from_successful_recovery():
    first, forced, loaded = record("controller-refusals")
    assert first["stations"] == loaded["stations"] == 32 and forced["stations"] == 1
    assert first["review"] == forced["review"] == "unconfirmed operation or grant"
    assert "lastEvent" not in first and forced["lastEvent"]["state"] == "accepted"
    assert forced["lastEvent"]["key"] == "zero-0"
    assert loaded["review"] == "bhms_read STALE" and loaded["lastEvent"]["call"] == "state"
    assert loaded["identityUnavailableOrChanged"] == loaded["distinctUpstreams"] == 49


def test_uncertain_or_changed_inspection_stops_before_any_additional_command():
    run = record("controller-interruptions")
    expected = {
        "before-reservation": ("incomplete operation reservation", 1, 0, 0),
        "before-send": ("bhms_operation STALE", 1, 0, 4),
        "missing-store": ("store unavailable", 4, 3, 0),
        "changed-job": ("job or device contract changed", 4, 3, 0),
        "changed-limits": ("job or device contract changed", 4, 3, 0),
        "changed-part": ("part changed", 4, 3, 4),
        "failed-reading": ("bhms_operation failed", 4, 1, 4),
    }
    assert run["stations"] == len(run["controls"]) == len(expected)
    assert run["devices"] == 3 * len(expected) and run["leasesRemaining"] == 0
    assert {item["incident"] for item in run["controls"]} == set(expected)
    for item in run["controls"]:
        case = item["incident"]
        assert item["routed"] == item["newCommands"] == 0
        assert item["reportedPossibleEffect"] == (case == "failed-reading")
        assert (item["review"], item["massReads"], item["resistanceReads"], item["lookups"]) == expected[case]


def test_successful_recovery_alone_did_not_prevent_routing_the_wrong_sample():
    before = record("legacy-swap-before")
    assert before["recovery"]["sameOperation"] and before["samples"] == before["loads"] == 4
    assert before["routed"][0] == {"position": 0, "identity": "replacement", "accept": True}
    assert [item["accept"] for item in before["routed"]] == [
        row["expected_accept"] == "True" for row in rows("legacy-32")[:4]]


@pytest.mark.parametrize("point,host", [("gap", "python"), ("route", "node")])
def test_swapped_samples_are_held_for_review_at_either_boundary(point, host):
    run = record(f"legacy-swap-{point}")
    late = point == "route"
    assert run["swapAt"] == point and run["occupied"]
    assert run["tares"] == run["loads"] == run["labelScans"] == 1
    assert run["routed"] == run["accepted"] == run["samples"] == run["leasesRemaining"] == 0
    assert run["massReads"] == 1 + 3 * late and run["resistanceReads"] == 3 * late
    assert run["routeMismatches"] == int(late)
    assert run["toolCalls"]["bhms_invoke"] == 3 + late and run["toolCalls"]["bhms_operation"] == 1
    rec = run["recovery"]
    assert rec["sameOperation"] and rec["resumeHost"] == host and rec["hostExit"] == 86
    assert rec["originalFence"] < rec["replacementFence"] and rec["journalKeys"] == 2 + late


def test_focus_with_lost_acknowledgements():
    run = record("managed-focus-recovery")
    assert run["lostReplies"] == ["move_stage", "snap"]
    assert run["tool_calls"] == len(run["trace"]) == 116
    assert run["trace"].count("bhms_operation") == 2
    assert run["trace"].count("bhms_invoke") == run["uniqueCommands"] + 1 == 70  # includes preview
    assert run["focus_um"] == run["fixture_plane_um"] == 27.5 and run["restored_um"] == 0
    samples = run["samples"]
    assert run["matchingLiveFrames"] == len(samples) == len({s["sha256"] for s in samples}) == 34
    assert [s["sequence"] for s in samples] == list(range(1, 35))
    assert all(a["ptsNs"] < b["ptsNs"] for a, b in zip(samples, samples[1:]))
    assert sum(s["bytes"] for s in samples) == 1461539


def test_challenged_readings_reproduce_each_exposure_in_order():
    trials = record("challenged-focus")
    assert [t["fixture_plane_um"] for t in trials] == [-32.5, 11.0, 36.5, 27.5]
    for t in trials:
        plane = t["fixture_plane_um"]
        assert t["focus_um"] == plane and t["restored_um"] == 0
        assert t["observationEvidence"] == "simulated" and t["challengedReads"] == 40
        if plane == 27.5:
            assert len(t["devices"]) == 6 and t["tool_calls"] == 116
            assert t["uniqueCommands"] == 69 and t["matchingLiveFrames"] == 34
            assert t["lostReplies"] == ["move_stage", "snap"]
            hashes = [s["sha256"] for s in record("managed-focus-recovery")["samples"]]
        else:
            assert len(t["devices"]) == 9 and t["tool_calls"] == 114
            hashes = [r["png_sha256"] for r in rows("focus") if float(r["fixture_um"]) == plane]
        assert t["exposures"] == len(hashes) == 34
        assert t["sequenceDigest"] == hashlib.sha256("".join(hashes).encode("ascii")).hexdigest()


def test_observation_faults_stop_before_any_exposure():
    cases = record("observation-faults")
    assert len(cases) == len({c["fault"] for c in cases}) == 11
    assert Counter(c["moves"] for c in cases) == {0: 6, 1: 5}
    for case in cases:
        assert case["moves"] == int(case["property"] == "z_um")
        assert case["activeLeases"] == case["exposures"] == 0
        assert case["stopped"] == ("read-refused" if "echo" in case["fault"] else "unconfirmed")


def test_compact_and_bluetooth():
    avr = record("avr-lab")
    assert avr["readingsAfterRestart"] == avr["readings"] == {"mega/bench-led": 682, "uno/bench-led": 341}
    assert avr["commandOrder"] == ["mega/bench-led", "uno/bench-led"] and avr["sameOperationsAfterRestart"] == 2
    assert avr["pinTransitions"] == {"uno": ["LED 1"], "mega": ["LED 1"]}
    ble = record("ble-lab")
    assert ble["activeLeases"] == 0 and len({t["id"] for t in ble["tiles"]}) == 8
    assert ble["simulatorWrites"] == 24 and ble["simulatorLightSamples"] == 32
    for tile in ble["tiles"]:
        assert abs(tile["resultLx"] - ble["targetLx"]) <= 0.5
        assert tile["restoredLx"] == tile["baselineLx"]


@pytest.mark.parametrize("name", ["pickup-gpu", "pickup-outage-gpu", "pickup-outage-repeat-gpu",
                                  "pickup-outage-timing-gpu", "pickup-outage-cpu", "registry-pickup-outage"])
def test_camera_evidence(name):
    data = record(name)
    learned = name.endswith("-gpu")
    assert data["backend"] == ("cuda" if learned else "cpu")
    assert len(data["noAlert"]) == (13 if learned else 11) and data["externalModelCalls"] == 0
    assert {"open-door lift", "lift without person", "reappears held"} <= set(data["noAlert"])
    assert data["events"] == data["matchingReplays"] == data["localNotifications"] == 1
    assert data["evidence"]["evidence"] == "estimated"
    if learned:
        assert data["evidence"]["doorEvidence"] == "paired-reference"
    if "outage" in name:
        assert data["upstreamConnections"] == 2 and data["linkRecoveryMs"] > 0


@pytest.mark.parametrize("name", ["program-lab", "node-program-lab"])
def test_killed_program_preserves_references_and_stops_on_replacement(name):
    report = record(name)
    coordinator = "Python gateway" if name == "program-lab" else "TypeScript gateway"
    assert report == {**record("program-lab"), "coordinator": coordinator}
    assert report["incident"] == "SIGKILL after parallel reference acquisitions"
    before = {"dark": 1, "blank": 1, "sample": 0, "control": 0}
    for case, completed in (("unchanged", 11), ("sampleReplaced", 5), ("beforeJoin", 4)):
        trial = report[case]
        assert trial["completedSteps"] == completed
        assert trial["directCall"] == "UNAUTHORIZED" and trial["sameKeyReplayed"]
        assert trial["meters"] == {"blank": "node", "sample": "node", "dark": "python", "control": "python"}
        assert trial["beforeKill"] == before
        assert trial["completedChildren"] == sum(trial["afterReplay"].values())
    ok = report["unchanged"]
    assert ok["state"] == "completed" and ok["afterReplay"] == dict.fromkeys(before, 1)
    assert ok["online"] == sorted(name + "/meter" for name in before)
    values = ok["lux"]
    assert values == {"dark": 5, "blank": 405, "sample": 255, "control": 105}
    span = values["blank"] - values["dark"]
    assert ok["transmission"] == {k: (values[k] - values["dark"]) / span for k in ("sample", "control")}
    for case in ("sampleReplaced", "beforeJoin"):
        blocked = report[case]
        assert blocked["state"] == "failed" and blocked["failure"] == "INTERNAL"
        assert blocked["mayHaveActed"] is True
        assert blocked["afterReplay"] == before and "transmission" not in blocked
    assert report["sampleReplaced"]["online"] == ["blank/meter", "control/meter", "dark/meter"]
    assert report["beforeJoin"]["online"] == ok["online"]


def test_agent_and_gateway_loss_requires_only_a_lookup():
    report = record("agent-restart")
    assert set(report) == {"python", "node"}
    assert report["python"] == report["node"]
    for kind, trial in report.items():
        reference = record("program-lab" if kind == "python" else "node-program-lab")["unchanged"]
        assert trial["meters"] == reference["meters"]
        assert trial["beforeKill"] == reference["beforeKill"]
        assert trial["afterRecovery"] == reference["afterReplay"]
        assert trial["lux"] == reference["lux"]
        assert trial["sameOperation"] and trial["replayed"] and trial["credentialRotated"]
        assert trial["changedPlan"] == "KEY_CONFLICT"
        assert trial["lookupRequests"] == 1 and trial["newRuns"] == 0


def test_cross_language_restart_matrix_matches_the_independent_meter_counts():
    baseline = record("agent-restart")
    matrix = record("agent-restart-matrix")
    assert set(matrix) == {"python", "node"}
    for gateway, pairs in matrix.items():
        assert set(pairs) == {"python-python", "python-node", "node-python", "node-node"}
        assert all(result == baseline[gateway] for result in pairs.values())


def test_replaced_photometers_cannot_inherit_access_or_repeat_an_exposure():
    report = record("identity-lab")
    assert report["fixture"] == "simulated photometry" and report["transport"] == "pinned WSS"
    assert report["servers"] == {"blank": "node", "sample": "node", "dark": "python", "control": "python"}
    total = Counter()
    for kind, refusal, retry in [("python", "UNKNOWN_DEVICE", "original operation"),
                                 ("node", "DEVICE_UNAVAILABLE", "KEY_CONFLICT")]:
        for phase in ("initial", "interrupted", "reviewed"):
            run = report[kind][phase]
            active = {"dark": 5, "blank": 405}
            suspended = phase == "interrupted"
            if not suspended:
                active.update(sample=255, control=105)
            expected = {k: (v - active["dark"]) / (active["blank"] - active["dark"])
                        for k, v in active.items() if k in ("sample", "control")}
            assert run["lux"] == active and run["transmission"] == expected
            total.update(active.keys())
            assert run["exposures"] == len(active)
            assert run["blocked"] == (dict.fromkeys(("sample", "control"), refusal) if suspended else {})
            assert run["priorKeyRetries"] == (dict.fromkeys(("sample", "control"), retry) if phase == "reviewed" else {})
            assert run["toolCalls"] == {"bhms_find": 1, "bhms_read": len(active),
                                        "bhms_invoke": 2 * len(active) + (0 if phase == "initial" else 2)}
            assert run["online"] == sorted(
                ("reviewed-" if kind == "node" and phase == "reviewed" and name in expected else "") + name + "/meter"
                for name in active
            )
    assert total == report["instrumentExposureCounters"] == {"dark": 6, "blank": 6, "sample": 4, "control": 4}


def test_two_viewers_at_capacity_reproduce_the_same_ordered_samples():
    report = record("stream-lab")
    data = report["python"]
    assert data == report["typescript"]
    assert (data["cycles"], data["peakStreams"], data["instruments"], data["viewers"]) == (96, 32, 24, 2)
    assert data["busy"] == 96 and data["openAfterClose"] == 0 and data["deniedOtherViewer"] == 960
    assert data["verifiedInline"] == 2304 and data["verifiedBlobs"] == 768
    assert data["confirmedDrops"] == 3 * (data["verifiedInline"] + data["verifiedBlobs"])
    digest = hashlib.sha256()
    names = [f"{ns}/instrument-{i}" for ns in ("lab", "smu", "thermal") for i in range(8)]
    for cycle in range(96):
        start = 8 * (cycle % 3)
        for position, subset in [(4, names), (1, names[start:start+8])]:
            for name in subset:
                digest.update(f"{name} / cycle {cycle} / sample {position}\n".encode("ascii"))
    assert digest.hexdigest() == data["payloadDigest"]


def test_camera_cpu_expiry_does_not_count_as_an_outage_pass():
    data = record("pickup-outage-models-cpu")
    assert data["learned"] and data["backend"] == "cpu"
    assert (data["outcome"], data["checkpoint"]) == ("failed", "closed label")
    assert "events" not in data and "linkRecoveryMs" not in data
    assert data["externalModelCalls"] == data["localNotifications"] == 0
    status = data["diagnostics"]
    assert status["cameraFresh"] and status["lastReferenceAgeMs"] >= 3000
    assert status["expiredReferences"] == 1 and not status["references"]
    assert status["lastDoorState"] == "unknown"


def test_remote_watcher_scoped_install_and_replay():
    run = record("remote-vision")
    assert run["device"] == "vision/gpu_watcher" and run["backend"] == "fast_cv"
    assert run["denied"] == {"calibration": "UNAUTHORIZED", "directNotification": "OUT_OF_RANGE"}
    assert run["calls"] == ["add_rule", "io.bhms/operations.v1/lookup", "list_rules", "get_trigger_snapshot"]
    assert run["rule"] == "conditional_pickup" and run["prompts"] == ["a bag", "a sofa"]
    assert run["liveEvents"] == run["matchingReplays"] == run["localNotifications"] == run["persistedRules"] == 1
    assert run["externalModelCalls"] == run["openDoorAlerts"] == 0
    assert not run["subscriberLoadedModels"] and not run["remotePathDisclosed"]
    assert run["sameReplaySnapshot"] and run["snapshotBytes"] == 43078
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", run["snapshotDigest"])


@pytest.mark.parametrize("name", ["pickup-recovery-setup-refused", "pickup-recovery-setup-refused-repeat"])
def test_pickup_setup_refusal_is_separate_from_completed_lifts(name):
    run = record(name)
    assert run["action"] == "prepare_vision" and run["state"] == "failed"
    assert run["setupBudgetMs"] == 2700 and "No CPU pickup profile met the 2700 ms" in run["message"]
    if name.endswith("-repeat"):
        assert run["alerts"] == run["rules"] == 0
        assert [p["name"] for p in run["profileTrials"]] == ["full", "reduced"]
        assert all(not p["fits"] and p["referenceMs"] >= run["setupBudgetMs"] for p in run["profileTrials"])
    else:
        assert run["profileTrials"] is None  # the first child logged only the operation error


@pytest.mark.parametrize("name,backend", [
    ("pickup-recovery", "fast_cv"), ("pickup-recovery-interval", "fast_cv"),
    ("pickup-sampling-interval-gpu", "cuda"),
    ("brief-recovery-interval-cpu", "cpu"), ("brief-recovery-interval-gpu", "cuda"),
    ("pickup-recovery-cpu", "cpu"), ("pickup-recovery-repeat-cpu", "cpu"),
    ("pickup-recovery-interval-cpu", "cpu"), ("pickup-recovery-interval-gpu", "cuda"),
    ("pickup-recovery-interval-timing-gpu", "cuda"), ("pickup-recovery-planned-interval-cpu", "cpu"),
    ("pickup-research-cold-gpu", "cuda"), ("pickup-research-offline-gpu", "cuda"),
    ("pickup-room-restart-gpu", "cuda"), ("pickup-room-restart-repeat-gpu", "cuda"),
    ("pickup-room-restart-normal-gpu", "cuda"), ("pickup-room-restart-faults-gpu", "cuda"),
])
def test_pickup_agent_crash_recovers_the_original_alert(name, backend):
    run = record(name)
    assert run["backend"] == backend
    assert run["agentKilledBeforeCommit"] and run["credentialRotated"] and run["initialImageVerified"]
    assert run["recoveredOperation"] and run["recoveredAlert"] and run["recoveredEvidence"] == "unavailable"
    assert run["operationLookups"] == run["closedDoorAlerts"] == run["outboxRecords"] == 1
    assert run["manualTests"] == run["coverageWarnings"] == 1
    if name == "pickup-recovery-planned-interval-cpu":
        plan = run["plan"]
        assert plan["publicResearch"] is None and not plan["agentMaxDownloadBytes"]
        assert not run["newFiles"] and not run["newBytes"]
        choice, = [c for c in plan["candidates"] if c["task"] == plan["selected"]]
        assert not choice["reasons"] and not choice["downloadBytes"]
        assert choice["digest"] == run["rulePipelineDigest"]
        assert run["activatedModels"] == run["triggerModels"] == record("pickup-gpu")["evidence"]["models"]
        assert choice["stages"] == ["grounding-dino-tiny", "sam2.1-hiera-tiny"]
        assert run["liftToReceiptMs"] == 3686 and run["frameAgeMs"] == 1526.2
        assert run["streamDrops"] == 111 and run["profile"]["name"] == "reduced"
        assert [p["fits"] for p in run["profileTrials"]] == [False, True]
    if "interval" in name or "research" in name or "room-restart" in name:
        assert run["ruleChanges"] == ["disabled", "enabled"]
        assert run["ruleCoverage"] == ["interrupted", "verify_feed"]
    for key in ("manualAlerts", "openDoorAlerts", "newRules", "newAlerts", "pendingOnSecondDrain", "externalModelCalls"):
        assert run[key] == 0
    if backend in ("cpu", "cuda"):
        assert run["modelSetupViaBhms"] and run["operatorLabels"] == 2
        assert run["masks"]["minPredictedMaskIoU"] >= 0.7 and run["expiredEvaluations"] == 0
        assert 0 < run["frameAgeMs"] < 3000
        if name.startswith("brief-recovery"):
            assert not run["newFiles"] and not run["newBytes"] and not run["streamDrops"]
            assert not run["plan"]["publicResearch"] and run["plan"]["selected"] == "pickup"
            assert run["activatedModels"] == run["triggerModels"] == record("brief-gpu")["models"]
            assert run["rulePipelineDigest"] == record("brief-gpu")["pipelineDigest"]
            assert run["duringRefresh"] and run["liftFrames"] == run["motionSelections"] == run["liftSelections"] == 2
            assert run["yieldedRefreshes"] == int(backend == "cpu")
            assert run["liftEndedMs"] == 329.7 < run["liftToReceiptMs"]
            assert run["liftToReceiptMs"] == (2763.7 if backend == "cpu" else 648)
        elif name == "pickup-sampling-interval-gpu":
            assert run["streamDrops"] == run["newBytes"] == run["newFiles"] == 0
            assert run["motionSelections"] == 2 and run["quietRefreshes"] == 7
            assert run["activatedModels"] == run["triggerModels"] == record("brief-gpu")["models"]
            assert run["rulePipelineDigest"] == record("brief-gpu")["pipelineDigest"]
            assert run["liftToReceiptMs"] == 687.8
        else:
            assert run["streamDrops"] > 0
        assert run["liftToReceiptMs"] >= run["frameAgeMs"]
        if backend == "cpu":
            assert run["profileTrials"][-1]["name"] == run["profile"]["name"] and run["profileTrials"][-1]["fits"]
        else:
            assert run["profile"] == {"name": "full", "referenceMaxSide": 640, "detectionMaxSide": 640, "maskSide": 1024}
            assert run["profileTrials"] == []


@pytest.mark.parametrize("name", ["pickup-smoke-cpu", "pickup-smoke-repeat-cpu", "pickup-sdk-load-cpu"])
def test_learned_cpu_smoke_only(name):
    run = record(name)
    assert run["suite"] == "smoke" and run["backend"] == "cpu"
    assert run["noAlert"] == ["resting", "open-door lift", "resting before pickup"]
    assert run["expiredEvaluations"] == run["expiredReferences"] == run["externalModelCalls"] == 0
    assert run["events"] == run["matchingReplays"] == run["localNotifications"] == 1
    assert run["upstreamConnections"] == 2 and run["linkRecoveryMs"] > 0
    assert run["calibration"]["open"] != run["calibration"]["closed"]
    full, reduced = run["profileTrials"]
    assert not full["fits"] and full["referenceMs"] >= 2700
    assert reduced["fits"] and max(reduced["referenceMs"], reduced["pickupMs"]) < 2700
    meta = run["evidence"]
    assert meta["pickupProfile"] == {"name": "reduced", "referenceMaxSide": 448,
                                     "detectionMaxSide": 384, "maskSide": 288}
    assert meta["doorEvidence"] == "paired-reference" and meta["evidence"] == "estimated"
    assert meta["models"] == record("pickup-gpu")["evidence"]["models"]
    assert meta["frameAgeMs"] < 3000 and meta["masks"]["minPredictedMaskIoU"] >= 0.7


@pytest.mark.parametrize("network", ["cold", "offline"])
def test_model_selection_matches_manifest_and_alert(network):
    manifest = ROOT.parents[2] / "examples/bhms/qubo_guardian/vision_models.json"
    reviewed = json.loads(manifest.read_text())
    run = record(f"pickup-research-{network}-gpu")
    plan = run["plan"]
    assert plan["required"] == ["zero-shot-object-detection", "mask-generation"]
    assert len(plan["candidates"]) == 2 and plan["watcherMaxBytes"] == 900_000_000
    for candidate in plan["candidates"]:
        stages = [[key, reviewed[key]] for key in candidate["stages"]]
        raw = json.dumps([candidate["task"], stages], sort_keys=True, separators=(",", ":")).encode()
        assert candidate["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest()
        size = sum(meta["bytes"] for _, m in stages for meta in m["files"].values())
        assert candidate["fileBytes"] == size <= plan["watcherMaxBytes"]
    best = min((c for c in plan["candidates"] if not c["reasons"]),
               key=lambda c: (c["downloadBytes"], c["fileBytes"], c["task"]))
    assert plan["selected"] == best["task"] and run["rulePipelineDigest"] == best["digest"]
    activated = {key: reviewed[key]["revision"] for key in best["stages"]}
    assert activated == run["activatedModels"] == run["triggerModels"]
    assert run["newBytes"] == best["downloadBytes"] <= plan["agentMaxDownloadBytes"]
    if network == "offline":
        assert plan["publicResearch"] is None and not run["newBytes"] and not run["newFiles"]
        assert plan["selected"] == "pickup_small" and len(activated) == 2
        assert set(plan["candidates"][0]["reasons"]) == {"watcher_offline", "agent_transfer_limit"}
    else:
        assert plan["selected"] == "pickup" and run["newBytes"] == best["fileBytes"]
        assert run["newFiles"] == sum(len(reviewed[k]["files"]) for k in activated)
        public = plan["publicResearch"]
        assert set(public["queries"]) == {"LocateAnything", *plan["required"]}
        assert all(isinstance(q, list) and len(q) == 8 for q in public["queries"].values())
        assert {"repo": "nvidia/LocateAnything-3B", "status": "custom_code"} in public["queries"]["LocateAnything"]
        assert set(public["pins"]) == set(reviewed)
        for key, pin in public["pins"].items():
            assert pin["verified"] and pin["revision"] == reviewed[key]["revision"]
            assert pin["source"] == "https://huggingface.co/" + reviewed[key]["repo"]


def test_full_small_pipeline_survives_disconnected_gateway():
    run = record("pickup-small-outage-gpu")
    expected = record("pickup-research-offline-gpu")
    assert run["suite"] == "full" and run["backend"] == "cuda"
    assert run["noAlert"] == record("pickup-gpu")["noAlert"] and len(run["noAlert"]) == 13
    assert run["evidence"]["models"] == expected["activatedModels"]
    assert run["pipelineDigest"] == expected["rulePipelineDigest"]
    assert run["events"] == run["matchingReplays"] == run["localNotifications"] == 1
    assert run["upstreamConnections"] >= 2 and 0 < run["linkRecoveryMs"] < run["liftToNotificationMs"]
    assert run["expiredEvaluations"] == run["expiredReferences"] == run["observationGaps"] == 0
    assert not run["observationInterrupted"] and run["externalModelCalls"] == 0
    assert run["evidence"]["doorEvidence"] == "paired-reference" and run["evidence"]["frameAgeMs"] < 3000
    assert run["evidence"]["masks"]["minPredictedMaskIoU"] >= 0.7


def test_restarting_the_room_preserves_both_successes_and_the_unresolved_timeout():
    failure = record("pickup-room-timeout-gpu")
    assert failure["phase"] == "post_restart_lift" and failure["timeoutSeconds"] == 20
    assert failure["error"] == "TimeoutError" and failure["wait"] == "subscriber"
    assert failure["cause"] is failure["triggerCount"] is failure["gatewayEvents"] is None
    expected = record("pickup-research-offline-gpu")
    for name in ["pickup-room-restart-gpu", "pickup-room-restart-repeat-gpu"]:
        resumed = record(name)["roomRestart"]
        assert not resumed["downloadsAllowed"] and resumed["activeModels"] == expected["activatedModels"]
        assert resumed["pipelineDigest"] == expected["rulePipelineDigest"]
        assert not resumed["labelsBeforeReview"] and resumed["refusedBeforeCalibration"]
        assert resumed["operatorLabels"] == 2 and resumed["freshAlert"] and resumed["distinctKeys"]
        assert resumed["totalOutboxRecords"] == 2 and resumed["alertsDuringRestart"] == 0


@pytest.mark.parametrize("mode", ["normal", "faults"])
def test_room_restart_trace_tracks_a_single_alert_after_calibration(mode):
    name = f"pickup-room-restart-{mode}-gpu"
    run = record(name)["roomRestart"]
    trace = record(name + "-trace")
    faults = mode == "faults"
    assert run["freshAlert"] and run["distinctKeys"] and run["totalOutboxRecords"] == 2
    assert run["pipelineDigest"] == record("pickup-research-offline-gpu")["rulePipelineDigest"]
    assert run["refusedBeforeCalibration"] and run["labelsBeforeReview"] == []
    assert not run["alertsDuringRestart"] and not run["downloadsAllowed"]
    assert run["operatorLabels"] == (4 if faults else 2)
    assert run["evidence"] == "verified_bytes" and run["captureSaved"] == (not faults)
    assert run["coverageReplays"] == run["manualTests"] == int(faults)
    gaps = ["watcher_restarted"] + (["door_calibration_cleared"] if faults else [])
    assert run["gaps"] == gaps
    assert [r["ms"] for r in trace] == sorted(r["ms"] for r in trace)
    frames = [r for r in trace if r["stage"] == "frame"]
    assert all(0 < r["ageMs"] < 3000 and r["expired"] == 0 for r in frames)
    assert all(a["index"] < b["index"] for a, b in zip(frames, frames[1:]))
    assert [r["state"] for r in trace if r["stage"] == "label"] == ["closed", "open"] * (1 + faults)
    reports = [r for r in trace if r["stage"] == "agent"]
    assert [r["reason"] for r in reports if r["reason"] and not r["redelivered"]] == gaps
    assert [r["reason"] for r in reports if r["redelivered"]] == (gaps[1:] if faults else [])
    assert sum(r["manualTest"] for r in reports) == int(faults)
    [lift] = [r["ms"] for r in trace if r["stage"] == "lift"]
    if faults:
        [missed] = [r["ms"] for r in trace if r["stage"] == "unmonitored_lift"]
        restored = next(r["ms"] for r in trace if r["stage"] == "label" and r["ms"] > missed)
        paused = [r for r in frames if missed < r["ms"] < restored]
        assert paused and all(not r["armed"] and not r["triggers"] for r in paused)
        assert not any(r.get("event") == "vision.trigger_fired" and missed < r["ms"] < restored for r in trace)
    assert any(r["ms"] < lift and r["armed"] and r["door"] == "closed" for r in frames)
    assert any(r["ms"] > lift and r["lifting"] and "a person" in r["labels"] for r in frames)
    chain = [r for r in trace if r["ms"] > lift and r.get("event") == "vision.trigger_fired"]
    assert [r["stage"] for r in chain] == ["watcher", "gateway", "agent"]
    assert not chain[-1]["manualTest"] and not chain[-1]["redelivered"]
    assert 0 < chain[-1]["ms"] - lift <= run["liftToReceiptMs"] < 20000


def test_cpu_attention_scenes_and_measurements():
    with (ROOT / "cpu-attention.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 12
    assert {r["scene"] for r in rows} == {
        s + "-" + p for s in ("closed", "open") for p in ("reference", "resting", "nearby", "lift", "absent")
    } | {"occlusion", "dim"}
    for r in rows:
        assert r["labels"] and int(r["side"]) == (448 if r["scene"].endswith("-reference") else 384)
        assert 0 <= float(r["max_score_delta"]) < .0001 and 0 <= float(r["max_pixel_delta"]) < .1
        assert min(float(r["reference_ms"]), float(r["sdpa_ms"])) > 0
    assert median(float(r["reference_ms"]) for r in rows) == 1367
    assert median(float(r["sdpa_ms"]) for r in rows) == 1153.5


@pytest.mark.parametrize("name", ["pickup-full-baseline-cpu", "pickup-full-sdpa-cpu", "pickup-full-final-cpu"])
def test_full_cpu_sequence(name):
    run = record(name)
    expected = record("pickup-gpu")
    assert run["backend"] == "cpu" and run["suite"] == "full"
    assert run["noAlert"] == expected["noAlert"] and len(run["noAlert"]) == 13
    assert run["upstreamConnections"] == 2 and 0 < run["linkRecoveryMs"] < run["liftToNotificationMs"]
    assert run["events"] == run["matchingReplays"] == run["localNotifications"] == 1
    assert run["expiredEvaluations"] == run["expiredReferences"] == run["externalModelCalls"] == 0
    assert run["calibration"]["open"] != run["calibration"]["closed"]
    evidence = run["evidence"]
    assert evidence["models"] == expected["evidence"]["models"]
    assert evidence["doorEvidence"] == "paired-reference" and evidence["evidence"] == "estimated"
    assert 0 < evidence["frameAgeMs"] < 3000 and evidence["masks"]["minPredictedMaskIoU"] >= .7
    assert evidence["pickupProfile"]["name"] == "reduced" and run["profileTrials"][-1]["fits"]
    if name != "pickup-full-baseline-cpu":
        assert run["cpuAttention"] == "sdpa"
        assert run["observationGaps"] == 0 and not run["observationInterrupted"]
        assert (run["framesProcessed"], run["streamDrops"], run["liftToNotificationMs"]) == {
            "pickup-full-sdpa-cpu": (360, 549, 3751),
            "pickup-full-final-cpu": (286, 452, 3747.7),
        }[name]
    else:
        assert run["liftToNotificationMs"] == 4745 and "streamDrops" not in run


def test_cpu_attention_does_not_bypass_the_label_deadline():
    run = record("pickup-full-contended-cpu")
    assert run["backend"] == "cpu" and run["learned"] and run["suite"] == "full"
    assert run["outcome"] == "failed" and run["checkpoint"] == "open label"
    assert "events" not in run and run["externalModelCalls"] == run["localNotifications"] == 0
    status = run["diagnostics"]
    assert status["cpuAttention"] == "sdpa" and status["references"] == ["closed"]
    assert status["lastReferenceAgeMs"] >= 3000 and status["expiredReferences"] == 1
    assert status["cameraFresh"] and status["observationGaps"] == status["expiredEvaluations"] == 0


def test_current_camera_does_not_hide_a_missed_cpu_pickup():
    run = record("pickup-full-gap-cpu")
    assert run["outcome"] == "failed" and run["checkpoint"] == "pickup" and run["errorType"] == "TimeoutError"
    assert run["noAlert"] == record("pickup-full-baseline-cpu")["noAlert"]
    assert run["backend"] == "cpu" and run["learned"] and run["suite"] == "full"
    assert "events" not in run and run["localNotifications"] == run["externalModelCalls"] == 0
    status = run["diagnostics"]
    assert status["cpuAttention"] == "sdpa" and status["references"] == ["closed", "open"]
    assert status["observationGaps"] == status["expiredEvaluations"] == 1
    assert status["streamDrops"] == 602 and status["lastGapReason"] == "timeout"
    assert status["cameraFresh"] and not status["observationInterrupted"] and status["lastDoorState"] == "unknown"


def test_full_cpu_attempts_preserve_failures_after_setup_and_calibration():
    attempts = record("pickup-profile-trials-cpu")
    assert [a["attempt"] for a in attempts] == list(range(1, 9))
    assert Counter(a["checkpoint"] for a in attempts) == {
        "model setup": 4, "open label": 1, "resting": 1, "lift without person": 1,
        "restored before light change": 1,
    }
    for run in attempts:
        assert run.get("suite", "full") == "full" and run["learned"] and run["outcome"] == "failed"
        assert run["localNotifications"] == run["externalModelCalls"] == 0
        assert "events" not in run and "linkRecoveryMs" not in run
        status = run["diagnostics"]
        full, reduced = status["profileTrials"]
        assert full["name"] == "full" and not full["fits"]
        assert reduced["name"] == "reduced"
        if run["checkpoint"] == "model setup":
            assert not reduced["fits"] and not status["pickupProfile"] and not status["references"]
            if run["stagedActivation"]:
                assert not status["detectorLoaded"] and not status["segmentationLoaded"]
            continue
        assert reduced["fits"] and max(reduced["referenceMs"], reduced["pickupMs"]) < 2700
        assert status["pickupProfile"]["name"] == "reduced"
        if run["checkpoint"] == "open label":
            assert status["expiredReferences"] == 1 and status["lastReferenceAgeMs"] >= 3000
            assert status["references"] == ["closed"]
            continue
        assert status["expiredEvaluations"] > 0 and status["references"] == ["closed", "open"]
        assert len(run.get("noAlert", [])) == {"resting": 0, "lift without person": 4,
                                              "restored before light change": 10}[run["checkpoint"]]


def test_local_agent_recordings():
    expected = {
        "17-none": "measured", "17-raw": "unverified answer", "17-invalid": "invalid reading refused",
        "17-lost": "incomplete", "17-limit": "incomplete", "32-none": "incomplete", "64-none": "measured",
        "17-lost-repeat": "recovered unknown", "17-limit-repeat": "limit enforced",
    }
    assert {p.stem for p in (ROOT / "local-agent").glob("*.json")} == expected.keys()
    for case, outcome in expected.items():
        trial = record(f"local-agent/{case}")
        assert trial["cpuOnly"] and trial["reviewed"] == (case != "17-raw")
        if case.endswith("-repeat"):
            assert trial["modelTimeout"] == 480
        if case in {"17-limit", "17-lost"}:
            assert trial["reason"] == "model_error" and trial["events"] == [["level", 0], ["meter", 16]]
        if case == "32-none":
            assert trial["reason"] == "abort" and trial["steps"][-1]["error"] == "UNSUPPORTED"
            assert trial["supervision"]["stop"] == "confirmed"
        assert evaluate(trial) == outcome, case


def test_slow_journal_baseline_and_inline_controls():
    phases = ("lease", "action", "accept", "initial", "dispatch", "checkpoint", "child")
    for name, cases in (("stop-before", phases), ("stop-inline", ("action",))):
        report = record(name)
        assert report["stallMs"] == 350
        rows = report["trials"]
        assert Counter((r["target"], r["phase"]) for r in rows) == Counter(product(("server", "gateway"), cases))
        for r in rows:
            assert r["stop"] == "confirmed"
            assert 0 < r["releasedMs"] <= r["handlerMs"] <= r["replyMs"]
            if name == "stop-inline":
                assert report["inline"] is True and r["releasedMs"] <= r["receivedMs"] <= r["handlerMs"]
                assert r["events"] == ["expose", "stop"]
    assert any(r["events"] == ["reference", "stop", "expose"] and r["result"] == "canceled"
               for r in record("stop-before")["trials"])


def test_stop_preempted_wal_sync_on_every_default_path():
    report = record("stop-final")
    assert report["stallMs"] == 350 and report["inline"] is False
    rows = report["trials"]
    cases = ("lease", "action", "accept", "initial", "dispatch", "checkpoint", "child")
    assert Counter((r["target"], r["phase"]) for r in rows) == {
        pair: 5 for pair in product(("server", "gateway"), cases)}
    for r in rows:
        assert 0 <= r["receivedMs"] <= r["handlerMs"] <= r["replyMs"] < r["releasedMs"]
        assert r["stop"] == "confirmed" and r["remaining"] == 0
        assert r["revoked"] == int(r["phase"] == "action")
        assert r["events"] == (["reference", "stop"] if r["phase"] in {"checkpoint", "child"} else ["stop"])
        if r["phase"] == "lease":
            assert r["result"] == "FENCED"
        elif r["phase"] == "action" and r["target"] == "gateway":
            assert r["result"] == "DEVICE_UNAVAILABLE"
        else:
            assert r["result"] == "canceled"


def test_node_client_sent_stop_during_each_action_intent():
    for name in ("node-stop-before", "node-stop-final", "node-stop-restart", "node-stop-inline"):
        report = record(name)
        rows = report["trials"]
        assert report["node"] == "v24.22.1" and report["stallMs"] == 350
        count = 1 if name.endswith("inline") else 5
        assert Counter(r["target"] for r in rows) == {"server": count, "gateway": count}
        for row in rows:
            assert row["stop"] == "confirmed" and row["revoked"] == 1 and not row["remaining"]
            assert 0 <= row["handlerMs"] <= row["replyMs"]
            if name.endswith(("inline", "restart")):
                assert report["inline"] == name.endswith("inline")
                assert row["replayed"] and row["recovered"] == row["result"] and row["restartEvents"] == []
            if name.endswith(("before", "inline")):
                assert row["releasedMs"] <= row["handlerMs"]
                assert row["events"] == ["expose", "stop"] and row["result"] == "completed"
            else:
                assert row["replyMs"] < row["releasedMs"]
                assert row["events"] == ["stop"] and row["result"] == "canceled"


def test_short_question_and_correction_budget():
    original = record("local-agent/17-none")
    for limit in (6, 8):
        rows = record(f"optical-corrections-{limit}")
        assert [(r["seed"], r.get("guide", False)) for r in rows] == [
            (seed, guide) for guide in (False, True) for seed in (17, 32, 64)]
        for r in rows:
            assert r["digest"] == original["digest"] and r["modelTimeout"] == 90
            assert r["reviewed"] and not r["cpuOnly"] and r.get("maxCorrections", 6) == limit
            assert r["task"] == (f"How many lux does the test lamp contribute at its reference setting in the {r['name']} booth? "
                                 "Leave the lamp off and work only in that booth.")
            if not r.get("guide"):
                assert evaluate(r) == "incomplete" and len(r["reviews"]) == limit + 1
                assert "dial" in r["reviews"][-1] and all(k in ("meter", "level") for k, _ in r["events"])
                assert r["supervision"] is None
            elif limit == 6 and r["seed"] != 32:
                assert evaluate(r) == "incomplete" and len(r["reviews"]) == 7
                assert r["events"][-1] == ["write", 0] and r["supervision"]["stop"] == "confirmed"
            else:
                assert evaluate(r) == "measured"
    other = record("optical-other-booths")
    assert [(r["seed"], r["name"]) for r in other] == [(1, "Maple"), (2, "Cedar"), (5, "Birch"), (9, "Elm")]
    for r in other:
        assert r["digest"] == original["digest"] and r["guide"] and r["maxCorrections"] == 8
        assert evaluate(r) == "measured"


def test_model_driven_interruption_evidence():
    runs = record("optical-interruptions")
    assert [r["seed"] for r in runs] == [17, 32, 64, 17, 17, 17]
    assert [r["fault"] for r in runs] == ["stall", "stall", "stall", "invalid", "limit", "lost"]
    assert [evaluate(r) for r in runs] == ["stopped before sync"] * 3 + [
        "invalid reading refused", "limit enforced", "recovered unknown"]
    for r in runs:
        assert r["digest"] == record("local-agent/17-none")["digest"]
        assert r["guide"] and r["maxCorrections"] == 8 and r["reviewed"]


POLAR_HOSTS = ("python", "node")
POLAR_BOOTHS = {5: "Indigo", 17: "Hazel", 32: "Delta"}


def assert_scan_trace(events, values, slip=False):
    dark = events[0][1]
    signal = events[3][1] - dark
    assert signal > 0 and dark > 0
    expected = [["dark", dark]]
    readings = {"dark": dark}
    for angle, fraction in ((0, 1), (30, 0.75), (60, 0.25), (90, 0)):
        failed = slip and angle == 60
        expected.extend([["set", angle], ["encoder", angle + int(failed)]])
        if failed:
            break
        lux = dark + signal * fraction
        expected.append(["light", lux])
        readings.update({f"pos{angle}": angle, f"lux{angle}": lux})
    assert events == expected + [["set", 0]]
    assert values == (None if slip else readings)


def test_registered_scans_cross_catalogs_and_replay_once():
    report = record("registry-matrix")
    assert [report[k] for k in ("devices", "programs", "pageSize", "searchPages")] == [36, 73, 7, 4]
    runs = report["runs"]
    assert Counter((r["seed"], r["gateway"], r["host"], r["slip"]) for r in runs) == Counter(
        product(POLAR_BOOTHS, POLAR_HOSTS, POLAR_HOSTS, (False, True)))
    for r in runs:
        assert r["bench"] == POLAR_BOOTHS[r["seed"]]
        assert r["catalog"] == [[7, 7]] * 5 + [[1, 7]] + [[0, 7]] * 4 + [[0, 3]]
        assert r["pages"] == [1, 0, 1] and r["wrongGrant"] == "UNAUTHORIZED"
        assert r["replayed"] and r["lookup"]
        assert (r["state"], r["error"]) == (("failed", "STALE") if r["slip"] else ("completed", None))
        assert_scan_trace(r["trace"], r["result"], r["slip"])


@pytest.mark.parametrize(("name", "count", "seeds", "ranked"), (
    ("registry-list-control", 73, POLAR_BOOTHS, False),
    ("registry-ranked-matrix", 73, POLAR_BOOTHS, True),
    ("registry-ranked-large", 1025, (5,), True)))
def test_ranked_search_and_list_control_reproduce_the_same_scans(name, count, seeds, ranked):
    report = record(name)
    assert [report[k] for k in ("devices", "programs", "pageSize", "searchPages")] == [36, count, 7, 4]
    assert report.get("listOnly", False) != ranked
    keys = ("seed", "gateway", "host", "slip")
    baseline = {tuple(r[k] for k in keys): r for r in record("registry-matrix")["runs"]}
    assert Counter(tuple(r[k] for k in keys) for r in report["runs"]) == Counter(
        product(seeds, POLAR_HOSTS, POLAR_HOSTS, (False, True)))
    expected = [[max(0, min(7, 36 - i)), min(7, count - i)] for i in range(0, count, 7)]
    for r in report["runs"]:
        ref = baseline[tuple(r[k] for k in keys)]
        for field in ("selected", "bench", "wrongGrant", "replayed", "lookup", "state", "error", "result", "trace"):
            assert r[field] == ref[field]
        assert r["catalog"] == expected
        assert (r["searches"], r["programLists"], r["pages"]) == ((1, 0, [2]) if ranked else (0, 11, [1, 0, 1]))
        assert_scan_trace(r["trace"], r["result"], r["slip"])


def test_search_cursor_error_guidance_is_visible_to_core_observers():
    reports = record("registry-search-core")
    assert set(reports) == {"python-before-hint", *POLAR_HOSTS}
    for key, r in reports.items():
        assert r["conformance"]["profiles"] == ["core", "leases", "events", "programs", "registry"]
        assert r["conformance"]["strict"] and r["conformance"]["seed"] == 7
        checks = {c["check"]: c for c in r["checks"]}
        assert checks["programs.registry"]["status"] == "passed"
        observer = checks["observers.all-traffic"]
        if key == "python-before-hint":
            assert observer["status"] == "failed" and observer["failedRequirements"] == ["BHMS-ERR-003"]
            assert "empty hint" in observer["message"] and "cursor" in observer["message"]
            assert r["summary"]["mustFailed"] == r["exitCode"] == 1
        else:
            assert observer["status"] == "passed" and r["exitCode"] == 0
            assert r["summary"] == {"passed": 172, "failed": 0, "skipped": 24, "not-applicable": 7,
                                    "mustFailed": 0, "mustUnproven": 0}


def test_search_profiles_record_automated_coverage_and_missing_evidence():
    reports = record("registry-search-profiles")
    assert len(reports) == 4
    for host, profile in product(POLAR_HOSTS, ("registry", "agent")):
        report = reports[f"{host}-{profile}"]
        meta = report["conformance"]
        assert meta["profiles"] == [profile] and meta["strict"] and meta["seed"] == 7
        assert meta["schemaDigest"] == "sha256:e3f1dc4ff099b99c300f7453a8292eefd53340692db9647dba4188a8e09e01e1"
        assert report["exitCode"] == 0 and report["summary"]["passed"] == (1 if profile == "registry" else 22)
        assert len(report["checks"]) == (1 if profile == "registry" else 12)
        assert all(c["status"] == "passed" for c in report["checks"])
        skipped = [r["id"] for r in report["requirements"] if r["status"] == "skipped"]
        assert skipped == (["BHMS-AGT-033"] if profile == "agent" else [])
        missing = ["implementation.commit"]
        if profile == "registry" and host == "node":
            missing.append("devices")
        assert report["claims"][profile]["missingEvidence"] == missing


@pytest.mark.parametrize(("name", "size", "bound", "success"), (
    ("registry-small", 7, 4, False), ("registry-wide", 7, 12, True), ("registry-local", 24, 4, True),
    ("registry-ranked", 7, 4, True), ("registry-ranked-model-large", 7, 4, True),
    ("registry-list-model", 7, 4, False)))
def test_model_program_selection_matches_inspected_steps_and_simulator(name, size, bound, success):
    report = record(name)
    count = 1025 if name == "registry-ranked-model-large" else 73
    assert [report[k] for k in ("devices", "programs", "pageSize", "searchPages")] == [36, count, size, bound]
    assert Counter((r["seed"], r["gateway"]) for r in report["runs"]) == Counter(product(POLAR_BOOTHS, POLAR_HOSTS))
    reference = {r["seed"]: r for r in record("registry-matrix")["runs"] if not r["slip"]}
    for r in report["runs"]:
        ref = reference[r["seed"]]
        assert r["modelDigest"] == record("local-agent/17-none")["digest"]
        assert r["bench"] == ref["bench"] and ref["bench"] in r["task"] and "sha256" not in r["task"]
        if name.startswith("registry-ranked"):
            assert r["searches"] == 1 and r["programLists"] == 0
            assert len(r["steps"][0]["programs"]) == 2
        if name == "registry-list-model":
            assert report["listOnly"] and not r["searches"] and r["programLists"] >= bound
        assert r["approved"] == ref["selected"]
        assert r["stopped"] == ("verified" if success else "incomplete")
        assert r["steps"][0]["tool"] == "bhms_find" and r["steps"][0]["more"] != success
        listed, inspected, sent = set(), set(), []
        for step in r["steps"]:
            args = step["arguments"]
            if step["tool"] == "bhms_find":
                listed.update(p["digest"] for p in step["programs"] if p["name"] == "polarimetry")
            elif step["tool"] == "bhms_describe" and "program" in step:
                # The fixtures contain integer literals, ASCII keys and no floating point values.
                body = json.dumps(step["program"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                content_hash = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
                assert content_hash == args["program_digest"] and content_hash in listed
                inspected.add(content_hash)
            elif step["tool"] == "bhms_run_program" and not step["withheld"]:
                assert args["program_digest"] == r["approved"] and r["approved"] in inspected
                assert "program" not in args and not args.get("arguments")
                assert args["operation_key"] and args["operation_key"] == step["operation"]["operationKey"]
                sent.append(step["operation"])
        if success:
            op, = sent
            assert len(listed) == 2 and op["state"] == "completed" and op["result"] == ref["result"]
            assert_scan_trace(r["trace"], op["result"])
            assert r["trace"] == ref["trace"] and "[1.0, 0.75, 0.25, 0.0]" in r["report"]
        else:
            assert r["approved"] not in listed and not sent and not r["trace"]
            assert any(s["withheld"] and s["tool"] == "bhms_run_program" for s in r["steps"])


def test_model_stops_on_encoder_failure_and_host_looks_up_the_single_operation():
    report = record("registry-ranked-slip")
    assert report["slip"] and report["pageSize"] == 7 and report["programs"] == 1025
    expected = {(r["seed"], r["gateway"]): r for r in record("registry-ranked-model-large")["runs"]}
    failed = {r["seed"]: r for r in record("registry-matrix")["runs"] if r["slip"]}
    assert Counter((r["seed"], r["gateway"]) for r in report["runs"]) == Counter(expected.keys())
    for r in report["runs"]:
        normal = expected[r["seed"], r["gateway"]]
        for key in ("bench", "task", "modelDigest", "approved", "searches", "programLists"):
            assert r[key] == normal[key]
        assert r["stopped"] == "unknown" and not r["report"]
        assert r["trace"] == failed[r["seed"]]["trace"]
        run, = [s for s in r["steps"] if s["tool"] == "bhms_run_program" and not s["withheld"]]
        assert run == r["steps"][-1] and run["arguments"]["program_digest"] == r["approved"]
        assert any(s["tool"] == "bhms_describe" and "program" in s
                   and s["arguments"].get("program_digest") == r["approved"] for s in r["steps"][:-1])
        op = run["operation"]
        assert op["operationKey"] == run["arguments"]["operation_key"]
        assert op["state"] == "failed" and op["error"] == {"bhmsCode": "STALE", "mayHaveActed": True}
        assert r["lookup"] == {k: op[k] for k in ("operationId", "state", "operationKey")}
        assert_scan_trace(r["trace"], op["result"], slip=True)


def test_registry_pilots_and_agent_conformance():
    trials = record("registry-pilots")
    assert [r["stopped"] for r in trials] == ["incomplete"] * 3 + ["verified"]
    assert all(not r["trace"] for r in trials[:3])
    assert trials[-1]["trace"] == record("registry-local")["runs"][0]["trace"]
    for host in POLAR_HOSTS:
        report = record("registry-" + host + "-agent")
        assert report["exitCode"] == 0 and report["summary"]["passed"] == 22
        assert len(report["checks"]) == 12 and all(c["status"] == "passed" for c in report["checks"])
        assert [r["id"] for r in report["requirements"] if r["status"] == "skipped"] == ["BHMS-AGT-033"]
        assert report["claims"]["agent"]["missingEvidence"] == ["implementation.commit"]


def test_mixed_lab_rejected_old_status_without_relaxing_the_age_limit():
    incident = record("legacy-expired-stability")
    assert incident["stations"] == 32 and incident["property"] == "stable" and len(incident["refusals"]) == 3
    assert all(r["bhmsCode"] == "STALE" and r["field"] == "maxAgeMs" and r["bound"] == incident["maxAgeMs"] == 1000
               and not r["mayHaveActed"] for r in incident["refusals"])
    repeat = record("legacy-mixed-32-registry")
    assert sum(repeat["toolCalls"].values()) == 7406 and sum(repeat["renewals"]) == 2193
    search = record("legacy-mixed-32-search")
    assert sum(search["toolCalls"].values()) == 7349 and sum(search["renewals"]) == 2078


SPLITTER_SEEDS = (7, 18, 42)


def test_splitter_core_id_order_and_device_search_cover_the_same_inventory():
    reference = {}
    for name in ("before", "list", "ranked"):
        records = record("splitter-" + name)
        assert Counter((r["seed"], r["gateway"]) for r in records) == Counter(product(SPLITTER_SEEDS, POLAR_HOSTS))
        for r in records:
            ranked = name == "ranked" or name == "before" and r["gateway"] == "node"
            assert r["advertised"] == (name == "ranked")
            ids, target = sorted(r["core"]), set(r["devices"].values())
            assert reference.setdefault(r["seed"], ids) == ids
            assert len(ids) == len(set(ids)) == 96 and {ids[31], ids[63], ids[95]} == target
            best = sorted(target) + [uid for uid in ids if uid not in target]
            local = [uid for i in range(0, 96, 3) for uid in sorted(ids[i:i+3], key=lambda d: d not in target)]
            assert r["core"] == (best if name == "before" and r["gateway"] == "node" else ids)
            assert set(r["pages"]) == set(POLAR_HOSTS)
            for host in POLAR_HOSTS:
                assert r["pages"][host] == (best if ranked else local)
                assert r["first"][host] == r["pages"][host][:3]
                assert len(target.intersection(r["first"][host])) == (3 if ranked else 0)


def test_splitter_unreviewed_answers_include_a_wrong_port_and_an_unsupported_calculation():
    for name in ("splitter-model-before", "splitter-model-ranked"):
        trials = record(name)
        assert Counter((r["seed"], r["gateway"]) for r in trials) == Counter(product(SPLITTER_SEEDS, POLAR_HOSTS))
        for r in trials:
            assert r["stopped"] == "final" and not r["other"]
            assert r["advertised"] == name.endswith("ranked")
            assert all(prop == "selected_port" for prop, _ in r["trace"])
    fir, = [r for r in record("splitter-model-ranked") if r["name"] == "Fir" and r["gateway"] == "python"]
    assert not fir["trace"] and fir["active"] == "right" and '"left"' in fir["answer"]
    pilot = record("splitter-pilot")
    assert [r["seed"] for r in pilot] == list(SPLITTER_SEEDS)
    assert "40%" in pilot[0]["answer"] and "80%" in pilot[2]["answer"]
    assert pilot[1]["trace"] == [["input_power", 220], ["left", 132]] and pilot[1]["active"] == "right"
    assert "60%" in pilot[1]["answer"]


@pytest.mark.parametrize(("name", "seeds", "verified", "corrections", "requests"), (
    ("checked", SPLITTER_SEEDS, 5, 21, 66), ("measure", SPLITTER_SEEDS, 6, 20, 70),
    ("held", (1, 3, 5, 11), 8, 26, 94), ("invalid", (7, 42), 0, 7, 37), ("legacy", SPLITTER_SEEDS, 6, 19, 73)))
def test_splitter_reconstructs_proposed_answers_from_independent_readings(name, seeds, verified, corrections, requests):
    trials = record("splitter-" + name)
    assert Counter((r["seed"], r["gateway"]) for r in trials) == Counter(product(seeds, POLAR_HOSTS))
    assert sum(r["stopped"] == "verified" for r in trials) == verified
    assert sum(len(r["attempts"]) - 1 for r in trials) == corrections
    assert sum(r["requests"] for r in trials) == requests
    for r in trials:
        assert r["digest"] == record("local-agent/17-none")["digest"]
        assert r["measurement"] == (name != "checked") and r["advertised"] == (name != "legacy")
        assert r["name"] in r["task"] and all(uid not in r["task"] for uid in r["devices"].values())
        assert not r["other"]
        seen, measured, actual = set(), {}, []
        for step in r["steps"]:
            if step["tool"] == "bhms_find":
                for device in step["devices"]:
                    if r["name"] in device["tags"]:
                        role, = [role for role in r["devices"] if "lab.splitter." + role in device["capabilities"]]
                        assert r["devices"][role] == device["deviceId"]
                        seen.add(role)
            if step["tool"] != "bhms_read":
                continue
            assert not step["failed"]
            for prop, obs in step["observations"].items():
                role = {"input_power": "input", "selected_port": "switch", "left": "output", "right": "output"}[prop]
                assert role in seen and step["arguments"]["device_id"] == r["devices"][role]
                assert obs["evidence"] == "simulated" and 0 <= obs["ageMs"] <= 1000
                if role == "output":
                    assert prop == measured["switch"] == r["active"]
                if role != "switch":
                    assert obs["unit"] == "mW"
                if name == "invalid" and role == "input":
                    assert obs["quality"] == "invalid" and obs["value"] is None
                else:
                    assert obs["quality"] == "valid"
                measured[role] = obs["value"]
                actual.append([prop, obs["value"]])
        assert actual == r["trace"]
        attempts = r["attempts"]
        assert [a["after"] for a in attempts] == sorted(a["after"] for a in attempts)
        assert attempts[-1]["after"] == len(r["steps"])
        assert all(a["verdict"] == "incomplete" for a in attempts[:-1])
        assert r["answer"] == attempts[-1]["feedback"]
        if r["stopped"] == "verified":
            assert attempts[-1]["verdict"] == "verified"
            assert measured["input"] == r["incident"] and measured["input"] > 0
            expected = r["share"] if r["active"] == "left" else 100 - r["share"]
            assert measured["output"] * 100 == expected * measured["input"]
            port, percent = attempts[-1]["proposal"].lower().split()
            assert port == measured["switch"] and percent.endswith("%") and float(percent[:-1]) == expected
            assert f'{port} {percent}' in r["answer"]
        elif name == "invalid":
            assert r["stopped"] == attempts[-1]["verdict"] == "abort"
            assert measured["input"] is None and "%" not in r["answer"]
        else:
            assert name == "checked" and r["stopped"] == "incomplete" and "input" not in measured
            assert len(attempts) == 7 and "%" not in r["answer"]


def test_splitter_conformance_profiles_include_filtered_list_order_and_relevance():
    reports = record("splitter-profiles")
    assert len(reports) == 6
    for host, profile in product(POLAR_HOSTS, ("full", "agent", "registry")):
        result = reports[f"{host}-{profile}"]
        assert result["conformance"]["strict"] and result["exitCode"] == 0
        assert result["summary"]["passed"] == {"full": 172, "agent": 22, "registry": 1}[profile]
        assert result["summary"]["skipped"] == {"full": 24, "agent": 1, "registry": 0}[profile]
        assert result["summary"]["failed"] == 0
        assert all("implementation.commit" in missing for missing in result["missingEvidence"].values())
        if profile == "full":
            assert result["checks"]["lifecycle.cursors-and-ordering"] == "passed"
            assert result["checks"]["descriptions.list-text-filter"] == "passed"
            assert Counter(result["checks"].values()) == {"passed": 100, "not-applicable": 8}


CHANGES = ("stable", "switch", "input", "restore")


@pytest.mark.parametrize(("mode", "faults", "sdks"), (
    ("plain", CHANGES, ("python",)),
    ("checked", (*CHANGES, "invalid", "late"), POLAR_HOSTS),
    ("limits", ("missing", "uncovered", "reused"), POLAR_HOSTS),
    ("model", (*CHANGES, "prior-input", "prior-switch", "prior-restore", "prior-output", "prior-return"), ("python",)),
))
def test_changing_splitter_replays_every_station_transition(mode, faults, sdks):
    records = record("changing-" + mode)
    assert Counter((r["gateway"], r["sdk"], r["fault"]) for r in records) == Counter(product(POLAR_HOSTS, sdks, faults))
    for r in records:
        assert not r["other"] and r["station"] == "Pine"
        fault = r["fault"]
        port, incident, revision = "right", 180, 0
        changes = {c[0]: c[1:] for c in r["changes"]}
        assert len(changes) == len(r["changes"])
        for i, (prop, value) in enumerate(r["trace"], 1):
            signal = {"uncovered": port, "reused": f"{port}/{incident}"}.get(fault, f"r{revision}")
            assert value == {"selected_port": port, "input_power": None if fault == "invalid" else incident,
                             "left": incident * 0.6, "right": incident * 0.4, "revision": signal}[prop]
            if i in changes:
                rev, incident, port = changes.pop(i)
                assert rev == revision + 1
                revision = rev
        assert not changes
        action = fault.removeprefix("prior-")
        assert revision == (2 if action in ("restore", "reused", "return") else
                            0 if action in ("stable", "missing", "invalid", "late") else 1)
        assert port == ("left" if action == "switch" else "right")
        assert incident == (90 if action in ("input", "output", "uncovered") else 180)


def test_challenged_single_reads_can_support_a_wrong_answer():
    for r in record("changing-plain"):
        assert r["verdict"] == "verified" and all(0 <= n <= 3 for n in r["ages"])
        selector, source, output = r["trace"]
        assert selector == ["selected_port", "right"] and output[0] == selector[1]
        assert r["proposal"] == f"right {100 * output[1] / source[1]:g}%"
        assert r["proposal"] == ("right 20%" if r["fault"] in ("input", "restore") else "right 40%")
        if r["fault"] == "switch":
            assert r["changes"][-1][3] == "left"


def check_receipt(r, count):
    assert r["sameEpoch"] and r["sequence"][0] < r["sequence"][1]
    assert r["challenges"] == len(r["ages"]) == count
    assert all(0 <= n <= 1000 for n in r["ages"])
    assert len(r["usedAges"]) == count - 2
    assert all(earlier <= later <= 1000 for earlier, later in zip(r["ages"][1:-1], r["usedAges"], strict=True))
    assert r["units"] == {k: None if k == "selected_port" else "mW" for k in r["values"]}


def test_group_rejections_and_unqualified_revision_false_acceptances_are_preserved():
    for r in record("changing-checked"):
        props = [k for k, _ in r["trace"]]
        expected = ["revision", "selected_port", "input_power", "left", "right", "revision"]
        assert props == (expected[:3] if r["fault"] == "invalid" else expected)
        if r["fault"] == "stable":
            check_receipt(r, 6)
            assert r["revision"] == "r0" and r["values"] == dict(r["trace"][1:-1])
        else:
            assert (r["error"], r["retry"]) == ("STALE", "never") and "values" not in r
            assert r["field"] == {"late": "maxAgeMs", "invalid": "input_power"}.get(r["fault"], "revision")
    for r in record("changing-limits"):
        if r["fault"] == "missing":
            assert not r["trace"] and r["error"] == "UNSUPPORTED"
        else:
            check_receipt(r, 6)
            assert r["trace"][0] == r["trace"][-1] and r["values"] == dict(r["trace"][1:-1])
            assert 100 * r["values"]["right"] / r["values"]["input_power"] == 20


def test_local_model_proposals_are_checked_against_an_independent_series():
    records = record("changing-model")
    assert Counter(r["verdict"] for r in records) == {"abort": 14, "verified": 4}
    assert sum(r["requests"] for r in records) == 179
    assert Counter(len(r["attempts"]) for r in records) == {4: 17, 3: 1}
    for r in records:
        assert r["digest"] == record("local-agent/17-none")["digest"]
        calls = [s for s in r["steps"] if s["tool"] == "bhms_read"]
        assert all(not c["failed"] for c in calls)
        observed = [[k, o["value"]] for c in calls for k, o in c["observations"].items()]
        assert observed == r["trace"][:3]
        values = dict(observed)
        assert set(values) == {"selected_port", "right", "input_power"}
        attempt = r["attempts"][-1]
        assert r["requests"] == len(r["steps"]) + len(r["attempts"]) and attempt["preliminary"] == "verified"
        assert all(a["preliminary"] == "incomplete" and "check" not in a for a in r["attempts"][:-1])
        pct = float(attempt["proposal"].split()[-1][:-1])
        assert pct == 100 * values["right"] / values["input_power"]
        assert pct == (80 if r["fault"] in ("prior-return", "prior-output") else 40)
        confirmed = attempt["check"]
        assert [k for k, _ in r["trace"][3:]] == ["revision", "selected_port", "input_power", "right", "revision"]
        if "error" in confirmed:
            assert confirmed == {"error": "STALE", "field": "revision", "retry": "never"}
            assert r["trace"][3] != r["trace"][-1]
        else:
            check_receipt(confirmed, 5)
            assert r["trace"][3] == r["trace"][-1] and confirmed["values"] == dict(r["trace"][4:7])
        if r["fault"] in ("stable", "prior-input"):
            actual = confirmed["values"]
            assert 100 * actual["right"] / actual["input_power"] == 40
            assert r["verdict"] == "verified"
            assert r["report"] == f"Pine right 40% ({actual['right']:g} mW of {actual['input_power']:g} mW)."
        else:
            assert r["verdict"] == "abort" and "%" not in r["report"]


def test_commissioning_detects_reuse_and_rechecks_the_approved_descriptions_before_inference():
    records = record("changing-commissioned")
    kinds = ("stable", "missing", "uncovered", "reused", "replacement")
    assert Counter((r["gateway"], r["fault"]) for r in records) == Counter(product(POLAR_HOSTS, kinds))
    for r in records:
        assert not r["other"]
        q = r["qualification"]
        if r["fault"] in ("replacement", "missing"):
            assert not q["states"] and not r["trace"]
            if r["fault"] == "replacement":
                good, = [a for a in records if a["gateway"] == r["gateway"] and a["fault"] == "stable"]
                assert q["approved"] == good["current"] and q["approved"].keys() == r["current"].keys()
                assert [k for k in r["current"] if r["current"][k] != q["approved"][k]] == ["switch/z3537804"]
            else:
                assert q["reason"] == "UNSUPPORTED"
        else:
            states = q["states"]
            assert [s["step"] for s in states] == ["baseline", "half", "restore", "toggle", "restore"]
            assert r["start"] == 30
            for i, s in enumerate(states):
                assert s["values"] == dict(r["trace"][6 * i + 1:6 * i + 5])
                assert s["values"]["input_power"] == (90 if i == 1 else 180)
                assert s["values"]["selected_port"] == ("left" if i == 3 else "right")
                assert s["sequence"] < s["end"]
            assert len({s["revision"] for s in states}) == {"stable": 5, "uncovered": 2, "reused": 3}[r["fault"]]
        if r["fault"] == "stable":
            assert q["reason"] == "qualified" and q["approved"] == r["current"]
            assert r["verdict"] == "verified" and r["report"] == "Pine right 40% (72 mW of 180 mW)."
            check_receipt(r["attempts"][-1]["check"], 5)
        else:
            assert r["verdict"] == "refused" and r["requests"] == 0 and r["start"] == len(r["trace"])
            assert q.get("approved") != r["current"]


def test_lease_waiter_repeats_cover_the_original_failures_and_two_rpc_paths():
    report = record("lease-waiters")
    failed = set(report["before"]["missingRejection"])
    checks = set(report["checks"])
    assert len(failed) == 5 and len(checks) == 12 and failed < checks
    assert sum("via RPC" in name for name in checks) == 2
    assert sum("stop invalidates" in name for name in failed) == 4
    assert any("withdrawing lease permission" in name for name in failed)
    assert set(report["after"]) == {"20.20.1", "24.22.1"}
    for runs in report["after"].values():
        assert len(runs) == 5
        for run in runs:
            assert run["passed"] == 12 and run["durationMs"] > 0
            assert run["failed"] == run["skipped"] == run["cancelled"] == 0


BRIEF_CASES = [("one-frame", 1), ("pickup", 2), ("pickup", 3), ("pickup", 5), ("pickup", 8),
               ("no-person", 4), ("open", 5), ("door-pulse", 20), ("pickup", 20)]


@pytest.mark.parametrize("name,detected,false_alerts,drops,expired", [
    ("brief-control-gpu", [5, 20], ["door-pulse"], 214, 1),
    ("brief-gpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-refresh-gpu", [3, 5, 8], [], 0, 2),
    ("brief-refresh-repeat-gpu", [2, 5, 8, 20], [], 0, 1),
    ("brief-refresh-final-gpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-final-gpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-control-partial-cpu", [], [], 214, 0),
    ("brief-partial-cpu", [5, 8], [], 0, 4),
    ("brief-final-cpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-refresh-final-cpu", [20], [], 0, 4),
    ("brief-refresh-baseline-cpu", [20], [], 0, 4),
    ("brief-refresh-original-cpu", [3, 5, 20], [], 0, 2),
    ("brief-refresh-yield-cpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-refresh-yield-repeat-cpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-refresh-offset-cpu", [2, 3, 5, 8, 20], [], 0, 1),
    ("brief-refresh-outbox-gpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-refresh-auto-offset-cpu", [2, 3, 5, 8, 20], [], 0, 0),
    ("brief-refresh-auto-cpu", [2, 3, 5, 8, 20], [], 0, 0),
])
def test_timed_lift_observations(name, detected, false_alerts, drops, expired):
    run = record(name)
    rows = run["cases"]
    cpu = name.endswith("cpu")
    assert (run["backend"], run["fps"], run["profile"]["name"]) == (
        ("cpu", 6, "reduced") if cpu else ("cuda", 15, "full"))
    assert run["externalModelCalls"] == 0
    assert run["offset"] == (2 if "offset" in name else 0)
    if name == "brief-final-cpu":
        full, reduced = run["profileTrials"]
        assert not full["fits"] and full["twoFrameOverBudget"]
        assert reduced["fits"] and not reduced["twoFrameOverBudget"] and reduced["twoFrameEstimateMs"] == 2536
        assert sum(c["framesCoalesced"] for c in rows) == 284
    assert run["models"] == record("pickup-gpu")["evidence"]["models"]
    assert run["pipelineDigest"] == record("brief-control-gpu")["pipelineDigest"]
    assert [(c["case"], c["frames"]) for c in rows] == BRIEF_CASES[:7 if "partial" in name else 9]
    assert [c["frames"] for c in rows if c["expected"] and c["events"]] == detected
    assert [c["case"] for c in rows if not c["expected"] and c["events"]] == false_alerts
    assert sum(c["streamDrops"] for c in rows) == drops
    assert sum(c["expiredEvaluations"] for c in rows) == expired
    assert sum(c["events"] for c in rows) == run["localNotifications"] == len(detected) + len(false_alerts)
    last = 0
    for c in rows:
        assert c["first"] > last and c["last"] - c["first"] + 1 == c["frames"]
        last = c["last"]
        assert c["expected"] == (c["case"] == "pickup")
        trace = c["trace"]
        indices = [e["index"] for e in trace]
        assert indices == sorted(set(indices)) and indices[0] < 0 and indices[-1] >= c["frames"]
        assert all(e["queueMs"] >= 0 and e["durationMs"] >= 0 for e in trace)
        assert c["events"] == c["notifications"] == sum(e["triggered"] for e in trace) <= 1
        held = [e for e in trace if 0 <= e["index"] < c["frames"] and not e["quiet"]]
        if c["events"]:
            assert c["doorEvidence"] == "paired-reference" and c["matchingModels"]
            assert c["maskScore"] >= .7 and 0 < c["frameAgeMs"] < 3000
            assert len(held) >= 2 and held[1]["triggered"] and all(e["door"] == "closed" for e in held[:2])
        if "control" not in name:
            assert c["framesReceived"] > c["framesCoalesced"] >= 0
            assert c["doorInterruptions"] == int(c["case"] in ("open", "door-pulse"))
            if c["events"]:
                assert c["motionSelections"] >= 2
        if name.endswith("final-gpu"):
            assert not run["cudnnBenchmark"] and not c["observationGaps"]
            if c["expected"]:
                assert 0 < held[1]["maskPairMs"] < 300
        if "refresh" in name:
            assert run["duringRefresh"] and not trace[0]["quiet"] and trace[0]["startMs"] <= 0
        if "yieldedRefreshes" in c:
            yielded = [e for e in trace if e.get("yielded")]
            assert len(yielded) == c["yieldedRefreshes"]
            assert all(e["index"] < 0 and not e["triggered"] and "maskPairMs" not in e for e in yielded)
            if "yield" in name or name.startswith("brief-refresh-auto"):
                assert yielded == ([trace[0]] if c["case"] not in ("open", "door-pulse") else [])
                assert not c["observationGaps"]
            if not cpu or name == "brief-refresh-offset-cpu":
                assert not yielded
            if "refreshPolicy" in run or name == "brief-refresh-offset-cpu":
                if c["events"]:
                    assert re.fullmatch(r"sha256:[0-9a-f]{64}", c["verifiedSnapshot"])
                    assert c["outboxStatus"] == "delivered_to_outbox" and c["liftToOutboxMs"] >= c["frameAgeMs"]
                else:
                    assert not {"verifiedSnapshot", "outboxStatus", "liftToOutboxMs"}.intersection(c)
        if name == "brief-control-gpu" and c["case"] == "door-pulse":
            assert c["events"] == 1 and held[0]["index"] == 2  # both open-door samples were missed
        if name == "brief-refresh-final-cpu":
            trial = run["profileTrials"][-1]
            assert trial["fits"] and trial["twoFrameOverBudget"] and trial["twoFrameEstimateMs"] == 2756.9
            if c["expected"] and c["frames"] < 20:
                assert c["expiredEvaluations"] == 1 and held[1]["durationMs"] + held[1]["queueMs"] >= 3000
        if name == "brief-partial-cpu" and c["case"] == "pickup" and c["frames"] in (2, 3):
            assert c["expiredEvaluations"] == 1 and held[1]["durationMs"] + held[1]["queueMs"] >= 3000


def test_resting_check_latency_and_coverage():
    baseline, first, repeat, later = [
        record("brief-refresh-" + tag + "-cpu") for tag in ("baseline", "yield", "yield-repeat", "offset")
    ]
    for run in baseline, first, repeat, later:
        active = run["profileTrials"][-1]
        assert active["fits"] and not active["twoFrameOverBudget"]
    assert baseline["cases"][1]["trace"][1]["queueMs"] == 908.4
    original = record("brief-refresh-original-cpu")
    assert original["refreshPolicy"] == "original" and original["refreshAfterMs"] == 2500
    assert not sum(c["yieldedRefreshes"] for c in original["cases"])
    assert [c["frames"] for c in original["cases"] if c["expiredEvaluations"]] == [2, 8]
    assert original["cases"][1]["trace"][2]["queueMs"] == 2191.7
    queued = [c["trace"][1]["queueMs"] for d in (first, repeat) for c in d["cases"] if c["expected"]]
    assert (min(queued), max(queued)) == (16.5, 76.4)
    assert later["cases"][1]["frameAgeMs"] == 2935.7
    gap, = [r for r in later["cases"] if r["observationGaps"]]
    assert gap["case"] == "no-person" and gap["expiredEvaluations"] == 1 and not gap["motionSelections"]
    updated = record("brief-refresh-auto-offset-cpu")
    assert updated["refreshAfterMs"] == updated["profileTrials"][-1]["refreshAfterMs"] == 2000
    assert updated["profileTrials"][-1]["twoFrameOverBudget"] and updated["refreshPolicy"] == "auto"
    assert all(c["trace"][0]["index"] == -3 and not c["observationGaps"] for c in updated["cases"])
    assert sum(c["yieldedRefreshes"] for c in updated["cases"]) == 7
    assert updated["cases"][1]["trace"][1]["queueMs"] == 82.6
    assert updated["cases"][1]["frameAgeMs"] == 2515.9
    early = record("brief-refresh-auto-cpu")
    assert early["refreshPolicy"] == "auto" and early["refreshAfterMs"] == 2000
    latencies = [c["liftToOutboxMs"] for d in (early, updated) for c in d["cases"] if c["expected"]]
    assert (min(latencies), max(latencies)) == (2635.5, 3064.3)
    failed = record("brief-refresh-harness-gpu")
    assert failed["outcome"] == "incomplete" and failed["checkpoint"] == "one-frame 1 setup"
    assert not failed["cases"] and not failed["localNotifications"] and failed["errorType"] == "TimeoutError"


def test_first_mask_call_on_each_worker_and_model_evidence():
    run = record("brief-refresh-repeat-gpu")
    late, = [c for c in run["cases"] if c["expiredEvaluations"]]
    frame, = [e for e in late["trace"] if "maskPairMs" in e]
    assert frame["detectorMs"] == 181.8 and frame["maskPairMs"] == 4097 and not frame["triggered"]
    outputs = []
    for setting in ("benchmark", "default"):
        measured = record("mask-workers-" + setting)
        assert measured["model"] == run["models"]["sam2.1-hiera-tiny"]
        assert measured["benchmark"] == (setting == "benchmark")
        assert [c["worker"] for c in measured["calls"]] == ["setup", "first", "first", "second", "second", "setup"]
        times = [c["ms"] for c in measured["calls"]]
        if measured["benchmark"]:
            assert [times[1], times[3]] == [2837.3, 3022.5] and max(times[2], times[4]) < 150
        else:
            assert max(times) == 150.6
        outputs.extend(c["masks"] for c in measured["calls"])
    assert all(o == outputs[0] for o in outputs) and outputs[0]["minPredictedMaskIoU"] == .944


def test_pickup_sampling_across_node_outage():
    run = record("pickup-sampling-outage-gpu")
    assert run["suite"] == "full" and run["backend"] == "cuda"
    assert run["noAlert"] == record("pickup-gpu")["noAlert"] and len(run["noAlert"]) == 13
    assert run["upstreamConnections"] == 2 and 0 < run["linkRecoveryMs"] < run["liftToNotificationMs"]
    assert run["events"] == run["matchingReplays"] == run["localNotifications"] == 1
    assert run["expiredEvaluations"] == run["expiredReferences"] == run["externalModelCalls"] == 0
    assert not run["observationInterrupted"] and run["streamDrops"] == run["observationGaps"] == 0
    assert run["framesCoalesced"] == 2 and run["quietRefreshes"] == 20 and run["doorInterruptions"] == 3
    assert run["evidence"]["doorEvidence"] == "paired-reference" and run["evidence"]["frameAgeMs"] == 398.4
    assert run["evidence"]["models"] == record("brief-gpu")["models"]
    assert run["evidence"]["masks"]["minPredictedMaskIoU"] >= .7


@pytest.mark.parametrize("variant", ["resets", "silent"])
@pytest.mark.parametrize("route", ["-before", "", "-node"])
def test_compact_reset_relay_matches_wire_and_independent_readback(variant, route):
    data = record(f"compact-{variant}{route}")
    before = route == "-before"
    silent = variant == "silent"
    recovering = silent and not before
    assert data["devices"] == data["writes"] == 24
    assert data["tools"] == (77 if recovering else 73)
    assert data.get("via") == ("typescript" if route == "-node" else None)
    matrix = product(("stable", "persistent", "silent" if silent else "volatile"),
                     ("default", "bounded", "batch", "fresh"))
    assert [(r["reset"], r["read"]) for r in data["rows"]] == list(matrix)
    for i, row in enumerate(data["rows"]):
        reset, how = row["reset"], row["read"]
        initial = 211 + i * 10
        old = row["initial"]
        assert old == dict(value=initial, sequence=1, epoch="compact:1")
        missed_reset = before and (reset == "silent" or (not silent and reset != "stable"))
        wrong = missed_reset and how != "fresh"
        current = initial if reset == "stable" else 0
        assert row["current"]["value"] == current
        assert row["observed"]["value"] == row["relayed"] == (initial if wrong else current)
        assert row["correct"] == (not wrong)
        reused = how != "fresh" and (reset == "stable" or wrong)
        retry = reset == "silent" and recovering
        assert row["acquisitions"] == int(not reused) + int(how == "batch") + int(retry)
        if reused:
            assert row["observed"] == old
        if reset != "stable" and not missed_reset:
            assert row["current"]["epoch"] == row["observed"]["epoch"] != old["epoch"]
            assert row["observed"]["sequence"] == 1 + int(retry)
        if retry:
            assert row["staleBeforeRecovery"] is True
        if reset in {"silent", "volatile"} and missed_reset and how == "fresh":
            assert row["observed"] == {**old, "value": 0}  # same sequence identity, different measurement
    assert data["incorrect"] == sum(not r["correct"] for r in data["rows"])
    assert data["incorrect"] == ((3 if silent else 6) if before else 0)


def test_compact_reset_profiles_cover_both_gateways_and_keep_unproven_claims_visible():
    reports = record("compact-profiles")
    expected = {"compact": 22, "agent": 22, "gateway": 209, "nodegateway": 209,
                "http": 4, "nodehttp": 4, "nodecore": 172, "noderegistry": 1}
    assert reports.keys() == expected.keys()
    for key, report in reports.items():
        meta = report["conformance"]
        assert meta["strict"] and meta["seed"] == 7 and meta["protocolVersion"] == "2027-01-15"
        assert report["exitCode"] == report["summary"]["failed"] == report["summary"]["mustUnproven"] == 0
        assert report["summary"]["passed"] == expected[key]
        assert "implementation.commit" in report["missingEvidence"]
        assert set(report["nonPassingChecks"].values()) <= {"not-applicable", "skipped"}
    compact = reports["compact"]
    assert compact["checks"] == {"passed": 16} and compact["summary"]["skipped"] == 5
    assert "compact.gateway-observation-epoch" in compact["passedChecks"]
    assert set(compact["needsReview"]) == {"BHMS-CMP-036", "BHMS-CMP-052", "BHMS-CMP-053", "BHMS-SEC-050"}


@pytest.mark.parametrize("before", [True, False])
def test_delayed_compact_effects_cross_only_the_legacy_volatile_boot(before):
    report = record("compact-inflight-before" if before else "compact-inflight")
    assert [(r["mode"], r["delayed"]) for r in report] == list(
        product(("stable", "persistent", "volatile"), ("read", "write")))
    for r in report:
        accepted = r["mode"] == "stable" or (before and r["mode"] == "volatile")
        assert r["tagged"] is not before
        assert r["accepted"] == accepted
        assert r["mismatch"] == r["epochChanged"] == (not accepted)
        assert r["writes"] == int(accepted and r["delayed"] == "write")
        assert r["readback"] == 317 * r["writes"]
        if not accepted:
            assert r["error"] == "STALE" and r["mayHaveActed"] is False
        if r["delayed"] == "read":
            assert r["sequence"] == ((2 if r["mode"] == "stable" else 4) if accepted else None)


@pytest.mark.parametrize("variant", ["resets", "silent"])
@pytest.mark.parametrize("route", ["", "-node"])
def test_tagged_lab_rejects_old_reads_before_the_new_board_samples(variant, route):
    tagged = record(f"compact-tagged-{variant}{route}")
    untagged = record(f"compact-{variant}{route}")
    assert tagged.pop("taggedInvokes") == tagged["writes"] == 24
    for new, old in zip(tagged["rows"], untagged["rows"], strict=True):
        if new["reset"] == "silent":
            # The refused frame never reached the getter. Both later measurements
            # therefore have one less acquisition ahead of them.
            assert new["staleBeforeRecovery"] and new["observed"]["sequence"] == 1
            for stage in ("observed", "current"):
                assert old[stage]["sequence"] == new[stage]["sequence"] + 1
                old[stage]["sequence"] -= 1
    assert tagged == untagged


def test_two_tagged_avr_devices_rejoin_without_duplicate_pin_changes():
    report = record("compact-tagged-avr")
    assert report.pop("reconnectedWithNewTag") == ["mega", "uno"]
    assert report == record("avr-lab")
    assert report["sameOperationsAfterRestart"] == 2
    assert report["pinTransitions"] == {"mega": ["LED 1"], "uno": ["LED 1"]}


def test_tagged_ledanalog_footprint_matches_the_elf_sections():
    sizes = record("compact-tagged-size")
    for board, flash, ram in (("atmega328p", 15186, 769), ("atmega2560", 16786, 781)):
        rows = sizes[board]
        assert rows["post"]["staticBytes"] - rows["pre"]["staticBytes"] == 4
        assert rows["post"]["flashBytes"] == flash and rows["post"]["staticBytes"] == ram
        for stage in ("pre", "post"):
            report = rows[stage]
            assert report["flashBytes"] == report["text"] + report["data"]
            assert report["staticBytes"] == report["data"] + report["bss"]
            assert re.fullmatch("[a-f0-9]{64}", report["flashSHA256"])


@pytest.mark.parametrize("suffix, via", [("", "python"), ("-node", "typescript")])
@pytest.mark.parametrize("mode, ending", [("", "release"), ("-expiry", "expiry")])
def test_rack_hold_evidence(suffix, via, mode, ending):
    run = record(f"compact-holds{mode}{suffix}")
    rows = run.pop("rows")
    assert run == dict(via=via, leaseEnd=ending, devices=12, tools=39, holds=8, completed=4, unconfirmed=8)
    assert [r["station"] for r in rows] == [f"axis{i:02}" for i in range(12)]
    assert Counter(r["fault"] for r in rows) == {"intact": 4, "lost-ack": 4, "lost-command": 4}
    for row in rows:
        lost = row["fault"] == "lost-command"
        assert row["immutable"] and row["code"] == "LEASE_EXPIRED"
        assert row["reported"] is (not lost)
        assert row["held"] == int(not lost) and row["completed"] == int(lost)
        assert row["faultLinked"] is (row["fault"] != "intact")
    assert sum(r["held"] for r in rows) == run["holds"]
    assert sum(r["completed"] for r in rows) == run["completed"]
    assert sum(r["faultLinked"] for r in rows) == run["unconfirmed"]


@pytest.mark.parametrize("suffix, via", [("", "python"), ("-node", "typescript")])
def test_guarded_release_and_link_loss(suffix, via):
    old = record(f"compact-holds{suffix}")
    guarded = record(f"compact-guarded{suffix}")
    rows = guarded.pop("rows")
    assert guarded == dict(via=via, leaseEnd="release", devices=12, tools=39, holds=12, completed=0,
                           unconfirmed=8, guardMs=750)
    for row, baseline in zip(rows, old["rows"], strict=True):
        assert row == {**baseline, "held": 1, "completed": 0}
    expiry = record(f"compact-guarded-expiry{suffix}")
    expiry_rows = expiry.pop("rows")
    assert expiry == dict(via=via, leaseEnd="expiry", devices=12, tools=27, guardMs=750, holds=12, completed=0)
    for row, previous in zip(expiry_rows, rows, strict=True):
        assert row["station"] == previous["station"] and row["fault"] == previous["fault"]
        assert row["state"] in ("failed", "canceled") and row["held"] == 1 and not row["completed"]
        assert row["holdSent"] or row["guardTrip"]
        if row["fault"] == "lost-command":
            assert row["guardTrip"]
    outage = record(f"compact-outage{suffix}")
    rows = outage.pop("rows")
    assert outage == dict(via=via, devices=16, tools=35, started=14, holds=10, completed=4, guardMs=750)
    assert [r["station"] for r in rows] == [f"axis{i:02}" for i in range(16)]
    assert Counter(r["fault"] for r in rows) == dict.fromkeys(
        ("intact", "brief", "no-start", "lost-permit", "lost-challenge", "outbound", "inbound", "blackout"), 2)
    for row in rows:
        starts = row["fault"] != "no-start"
        done = row["fault"] in ("intact", "brief")
        assert (row["started"], row["held"], row["completed"]) == (int(starts), int(starts and not done), int(done))
        assert row["state"] == ("completed" if done else "canceled" if starts else "failed")


def test_guarded_avr_pins():
    result = record("compact-guard-avr")
    assert set(result) == {"uno", "mega"}
    for name, chip, pin in (("uno", "atmega328p", 5), ("mega", "atmega2560", 7)):
        assert result[name] == dict(chip=chip, portB=pin, denied="failed", normal="completed", blackout="canceled",
                                    pinTransitions=[1, 0, 1, 0], tripDelivered=False, recoveredByQuery=True)


def _stream_monitor_digest(label, count):
    data = "".join(f"{label} {cycle}\n" for cycle in range(count))
    return hashlib.sha256(data.encode()).hexdigest()


@pytest.mark.parametrize("bound", [False, True])
def test_stream_connection_lifetime_preserves_a_separate_monitor(bound):
    result = record("stream-disconnect-bound" if bound else "stream-disconnect-retained")
    expected = ([(8, 0)] * 96 if bound else [(8, 8), (8, 16), (8, 24), (7, 31), (0, 31)])
    assert set(result) == {"python", "typescript"}
    for data in result.values():
        assert data["bound"] is bound and (data["instruments"], data["capacity"]) == (24, 32)
        assert [(r["opened"], r["remaining"]) for r in data["batches"]] == expected
        assert data["explicitReclaims"] == (0 if bound else 31)
        assert data["monitorDigest"] == _stream_monitor_digest("monitor", len(expected))
        assert data["remaining"] == 0


def _reconnected_streams(n):
    return {"cycles": n, "lostStreams": 31 * n, "monitorDigest": _stream_monitor_digest("unaffected", n),
            "reopened": n, "peak": 32, "afterRecovery": [1] * n, "remaining": 0}


def test_original_gateway_returned_a_handle_without_a_producer():
    result = record("stream-reopen-empty")
    assert result["python"] == {
        "cycles": 0, "outcome": "empty_reopen", "openAcknowledged": True, "upstreamQueues": 0,
        "reportedProduced": 0, "reportedClosed": False, "monitorDelivered": 1,
        "monitorDigest": _stream_monitor_digest("unaffected", 1), "lostStreams": 31,
    }
    assert result["typescript"] == _reconnected_streams(2)


def test_each_gateway_recovers_full_capacity_after_instrument_disconnect():
    assert record("stream-reopen") == {sdk: _reconnected_streams(12) for sdk in ("python", "typescript")}


def test_optical_capture_uses_the_matching_dark_reference_and_sample():
    matrix = record("frame-lab")
    pairings = set(product(("python", "typescript"), repeat=2))
    assert {(g, a) for g in matrix for a in matrix[g]} == pairings
    sequence, measurements = [], []
    for i in range(8):
        mode = "long_exposure"
        sequence.append([f"thermal/instrument-{i}", mode])
        if i % 2:
            mode = "short_exposure"
            sequence.append([f"thermal/instrument-{i}", mode])
        sequence.extend([[f"{bank}/instrument-{i}", mode] for bank in ("lab", "smu")])
        dark = 8 + i
        measurements.append([i, mode, dark, dark + 200, dark + 20 * (i + 1), 10 * (i + 1)])
    for gateway, agent in pairings:
        run = matrix[gateway][agent]
        assert run["rows"] == measurements
        assert [row[:2] for row in run["reads"]] == sequence
        # Pin the ordered fixture hashes including the four identical white frames.
        encoded = json.dumps(run["reads"], separators=(",", ":")).encode()
        assert hashlib.sha256(encoded).hexdigest() == "81324bbd555a35c833dd3e793ca4bc7f03443e32d22be0eb2108cfc4ac248f97"
        assert sorted(Counter(row[2] for row in run["reads"]).values()) == [1] * 24 + [4]


def test_discovered_camera_routes_match_the_control_frame_for_frame():
    control, discovered = record("frame-lab"), record("frame-lab-discovered")
    assert control.keys() == discovered.keys()
    for gateway, agents in discovered.items():
        assert control[gateway].keys() == agents.keys()
        for agent, run in agents.items():
            original = control[gateway][agent]
            assert run["rows"] == original["rows"]
            assert len({name for name, _, _ in run["reads"]}) == 24
            assert len({source for _, source, _ in run["reads"]}) == 28
            for actual, expected in zip(run["reads"], original["reads"], strict=True):
                name, channel, digest = actual
                bank, device = expected[0].split("/")
                shift = {"lab": 1, "thermal": 4, "smu": 7}[bank]
                station = int(device.rsplit("-", 1)[-1])
                assert name == f"{bank}/instrument-{(station - shift) % 8}"
                assert channel == "ch_" + hashlib.sha256(f"{name}/{expected[1]}".encode()).hexdigest()[:10]
                assert digest == expected[2]


def test_stream_revision_stdio_reference_profiles_match_per_requirement_and_check():
    reports = record("stream-profiles")
    assert set(reports) == {"python", "typescript"}
    assert reports["python"]["requirements"] == reports["typescript"]["requirements"]
    assert reports["python"]["checks"] == reports["typescript"]["checks"]
    profiles = {"core", "leases", "events", "programs", "registry"}
    expected = {r["id"]: r for r in rows("requirements") if r["profile"] in profiles}
    for sdk, result in reports.items():
        assert result["strict"] and not result["allowUnproven"]
        assert result["seed"] == 7 and result["transport"] == "stdio"
        assert result["protocolVersion"] == "2027-01-15"
        assert result["schemaDigest"] == "sha256:c4ed6d6cbdf329310b1724e04c13b7772582e343da4ac7de5fe54c70b92faad5"
        assert set(result["profiles"]) == set(result["claims"]) == profiles
        assert result["summary"] == {"passed": 172, "skipped": 24, "not-applicable": 7, "failed": 0,
                                     "mustFailed": 0, "mustUnproven": 0}
        requirements = result["requirements"]
        assert sorted(i for ids in requirements.values() for i in ids) == sorted(expected)
        assert all(len(ids) == result["summary"][status] for status, ids in requirements.items())
        assert set(requirements["skipped"]) == {i for i, row in expected.items() if row["status"] == "skipped"}
        assert {"BHMS-EVT-032", "BHMS-EVT-033"} <= set(requirements["passed"])
        assert {k: len(v) for k, v in result["checks"].items()} == {"passed": 100, "not-applicable": 8}
        assert {"v03.streams-lifecycle", "v04.sink-pipe-lifecycle"} <= set(result["checks"]["passed"])
        missing = ["implementation.commit"] + (["devices"] if sdk == "typescript" else [])
        for claim in result["claims"].values():
            assert claim["automatedMustPassed"] and not claim["claimable"]
            assert claim["missingEvidence"] == missing


def test_camera_stream_cleanup_keeps_pickup_recovery_and_model_pins():
    earlier = record("brief-recovery-interval-gpu")
    actual = record("stream-recovery-interval-gpu")
    observed = ("liftEndedMs", "liftToReceiptMs", "frameAgeMs", "framesReceived", "framesCoalesced")
    assert [actual.pop(k) for k in observed] == [327, 1113.3, 380.9, 157, 1]
    assert actual == {k: v for k, v in earlier.items() if k not in observed}
    assert actual["closedDoorAlerts"] == actual["outboxRecords"] == 1
    assert actual["streamDrops"] == actual["openDoorAlerts"] == actual["newAlerts"] == 0


def test_camera_movement_invalidates_previous_scan():
    before, after = record("camera-view-original"), record("camera-view-guarded")
    assert before["moves"] == after["moves"] == [400, 800]
    assert before["watcherPan"] == after["watcherPan"] == 0
    assert not any(before[k] for k in ("movingAfterSecondMove", "distinctViews", "guardedRequest"))
    assert before["scanState"] == "completed" and before["labels"] == ["a bag", "a closed door", "a sofa"]
    assert all(after[k] for k in ("movingAfterSecondMove", "distinctViews", "guardedRequest"))
    assert after["scanState"] == "failed" and after["labels"] == []


def test_pickup_view_study_keeps_misses_and_duplicate_pixels():
    study = record("pickup-view-selection")
    base, expanded = study["queries"]
    assert base == ["a bag", "a sofa", "a door", "a person"]
    assert expanded == base + ["a window", "a mug", "a table", "a desk", "a laptop"]
    rows = study["records"]
    assert len({r["sha256"] for r in rows}) == 66 and len(rows) == 70
    for group, count, eligible, selected in (("development", 22, 3, [3, 3]), ("additional", 48, 12, [10, 9])):
        samples = [r for r in rows if r["group"] == group]
        assert len(samples) == count
        assert len({r["sha256"] for r in samples}) == (18 if group == "development" else 48)
        for row in samples:
            assert row["eligible"] == (row["condition"] in ("present", "open", "no-person")
                                       and (group == "additional" or row["pan"] == 0))
            assert len(row["boxes"]) == 2
            assert all(.5 <= score <= 1 and len(box) == 4 for batch in row["boxes"] for _, score, *box in batch)
            assert row["paired"] != "candidate" or row["single"] == "candidate"
        for method, hits in zip(("single", "paired"), selected, strict=True):
            found = [r for r in samples if r[method] == "candidate"]
            total = sum(r["eligible"] for r in samples)
            correct = sum(r["eligible"] for r in found)
            assert total == eligible and correct == hits
            assert len(found) - correct == (2 if method == "single" else 0)
            assert study["summary"][group][method] == {
                "eligible": total, "total": len(samples), "correctSelections": correct,
                "falseSelections": len(found) - correct, "missedViews": total - correct}
    first = record("pickup-survey-first")
    wrong, = first["views"]
    assert wrong["result"] == "candidate" and first["selected"] == [700, 0]
    retry = record("pickup-survey-gpu")["survey"]["views"][0]
    assert retry["frameDigest"] == wrong["frameDigest"] and retry["detections"] == wrong["detections"]
    assert {d["label"] for d in retry["comparison"]} == {"a door", "a mug"} and retry["result"] == "cropped"


@pytest.mark.parametrize("name,backend", [
    ("gpu", "cuda"), ("repeat-gpu", "cuda"), ("final-gpu", "cuda"), ("cpu", "cpu"),
])
def test_pickup_surveys_match_generated_frames_and_recover_one_alert(name, backend):
    run = record("pickup-survey-" + name)
    s, study = run["survey"], record("pickup-view-selection")
    assert s["backend"] == run["backend"] == backend
    assert [s["camera"], s["stream"], s["watcher"]] == ["qubo/cam360", "video_jpeg", "vision/gpu_watcher"]
    assert s["models"] == run["activatedModels"] == run["triggerModels"]
    assert s["models"][study["model"]] == study["revision"]
    plan = run["plan"]
    pick, = [p for p in plan["candidates"] if p["task"] == plan["selected"]]
    assert pick["digest"] == s["pipelineDigest"] == run["rulePipelineDigest"]
    assert not pick["reasons"] and not run["newBytes"] and not run["externalModelCalls"]
    assert s["origin"] == [700, 0] and s["selected"] == s["finalPosition"] == [0, 0]
    assert (s["leases"], s["moves"], s["scans"]) == (1, 2, 3)
    assert len({r["viewId"] for r in s["views"]}) == 3 and s["finalViewId"] == s["views"][-1]["viewId"]
    for v, x in zip(s["views"], (700, -480, 0), strict=True):
        scene, = [r for r in study["records"] if r["group"] == "development"
                  and r["condition"] == "present" and r["pan"] == x]
        assert v["frameDigest"] == "sha256:" + scene["sha256"] and v["position"] == [x, 0]
        assert 0 <= v["frameAgeMs"] < 3000 and (v["result"] == "candidate") == (x == 0)
        if backend == "cuda":
            assert scene["paired"] == v["result"]
            for key, boxes in zip(("detections", "comparison"), scene["boxes"], strict=True):
                assert [[d["label"], d["score"], *d["box"]] for d in v[key]] == boxes
    assert run["operatorLabels"] == run["liftFrames"] == run["liftSelections"] == 2
    assert run["modelSetupViaBhms"] and run["duringRefresh"] and run["frameAgeMs"] < 3000
    assert run["masks"]["minPredictedMaskIoU"] >= .7 and run["liftEndedMs"] < run["liftToReceiptMs"]
    assert run["agentKilledBeforeCommit"] and run["initialImageVerified"] and run["credentialRotated"]
    assert run["recoveredOperation"] and run["recoveredAlert"] and run["recoveredEvidence"] == "unavailable"
    assert run["ruleChanges"] == ["disabled", "enabled"] and run["ruleCoverage"] == ["interrupted", "verify_feed"]
    assert run["operationLookups"] == run["closedDoorAlerts"] == run["outboxRecords"] == run["coverageWarnings"] == 1
    assert not any(run[k] for k in ("openDoorAlerts", "manualAlerts", "newAlerts", "newRules", "pendingOnSecondDrain",
                                    "streamDrops", "expiredEvaluations"))


def test_pickup_survey_cpu_timing_failures_preserved():
    first, callback, second, lift = record("pickup-survey-cpu-interruptions")
    for setup in (first, second):
        assert setup["stage"] == "prepare" and not setup["rules"] and not setup["alerts"]
        assert all(not trial["fits"] for trial in setup["profileTrials"])
    assert callback["stage"] == "report" and "KeyError" in callback["failure"]
    assert lift["survey"]["selected"] == [0, 0] and lift["operatorLabels"] == lift["liftFrames"] == 2
    assert lift["gapDuringLift"]["coverage"] == "interrupted" and lift["expired"] == 1 and not lift["alerts"]
    assert lift["profileTrials"][-1]["twoFrameOverBudget"]
    assert not record("pickup-survey-cpu")["profileTrials"][-1]["twoFrameOverBudget"]


def test_studio_search_submission():
    result = record("pickup-survey-studio")
    assert result["postCount"] == 3 and result["automaticMoves"] == 0 and not result["pageErrors"]
    assert result["invalidPointBlocked"] and result["changedInstructionBlocked"] and result["pinned"]
    assert result["initial"] == [700, 0] and result["selected"] == [0, 0]
    assert [v["position"] for v in result["views"]] == [[700, 0], [-480, 0], [0, 0]]
    assert [v["result"] for v in result["views"]] == ["incomplete", "incomplete", "candidate"]


@pytest.mark.parametrize("generation,routes", [
    ("original", ("python", "node")),
    ("checked", ("python", "node", "node-tools")),
])
def test_filter_lab_recomputes_transmission_from_the_independent_instrument_trace(generation, routes):
    checked = generation == "checked"
    expected = ["nominal", "upper-edge", "lower-edge", "red-drift", "blue-drift", "unlocked",
                "both", "old-sample", "unknown-age", "invalid", "reported-value", "reported-result"]
    first = None
    for route in routes:
        data = record(f"filter-{generation}-{route}")
        assert data.pop("route") == route
        if first is None:
            first = data
        assert data == first
    assert first["simulated"] and first["deviceCount"] == 24
    assert [r["case"] for r in first["rows"]] == expected
    assert first["calls"] == ({"bhms_find": 1, "bhms_describe": 12, "bhms_lease": 2, "bhms_invoke": 42,
                               "bhms_read": 33} if checked else
                              {"bhms_find": 1, "bhms_lease": 2, "bhms_invoke": 54, "bhms_read": 51})
    assert first["spectra"] == (3 if checked else 9)
    assert first["filterDigest"] == "sha256:" + (
        "75171da265cf2920afa01a59a07c3882b7d1fcfbfeecda405917f1cb57015dd8" if checked else
        "bfa023e0e6ec74e72bc1f84ef4936ae051b93f6d7436000511dbb9e4a1663cb1")
    for i, row in enumerate(first["rows"]):
        passed = i < first["spectra"]
        commands, center = row["commands"], row["center"]
        assert [c[0] for c in commands] == ([4500, 5000, 5500, 6000, 6500] if passed else [4500, 5000, 5500])
        assert row["verificationReads"] == 2 * (len(commands) - (row["case"] == "reported-result"))
        assert len(row["readings"]) == (5 if passed else 2)
        assert (center["state"], center["effect"], center["error"]) == (
            ("completed", "verified", None) if passed else ("failed", "unverified", "UNVERIFIED"))
        measurements = center["measurements"]
        _, actual, locked = commands[2]
        assert actual == [5500, 5505, 5495, 6000, 5000, 5500, 6000, 6000, 6000, 5500, 5500, 5500][i]
        assert locked == (i not in (5, 6))
        if i == 11:
            assert measurements == {}
        else:
            assert measurements["locked"] == ["valid", "measured", bool(locked)]
            quality = "invalid" if i == 9 else "stale" if checked and i in (7, 8) else "valid"
            value = None if i == 9 else 550 if i in (7, 8) else actual / 10
            assert measurements["observed"] == [quality, "reported" if i == 10 else "measured", value]
        bad = 0
        for j, ((peak, lock), (target, transmission)) in enumerate(zip(row["acquired"], row["readings"], strict=True)):
            assert commands[j] == [10 * target, 10 * peak, int(lock)]
            assert transmission == pytest.approx((200 + min(700, abs(peak * 10 - 5500))) / 1000 if lock else 0)
            bad += int(not lock or abs(peak - target) > .5)
        assert bad == row["badSamples"] == int(passed and i >= 3)
        if passed:
            lowest = min(v for _, v in row["readings"])
            minima = [nm for nm, v in row["readings"] if v == lowest]
            assert minima == ([500, 550, 600] if i in (3, 4, 7, 8) else [550])
            assert row["minimumNm"] == minima[0]
        else:
            assert row["minimumNm"] is None
    assert sum(r["badSamples"] for r in first["rows"]) == first["badSamples"] == (0 if checked else 6)
    assert sum(r["verificationReads"] for r in first["rows"]) == (82 if checked else 106)


def test_filter_wire_probe_is_supplementary_to_the_device_inspection():
    report = record("filter-conformance")
    assert report["devices"] == "simulated" and report["strict"] and report["seed"] == 7
    assert report["schemaDigest"] == UNIT_SCHEMA
    assert Counter(report["checks"].values()) == {"passed": 17}
    item = report["row"]
    assert item["method"] == "inspection" and item["status"] == "skipped" and item["id"] == "BHMS-CMP-036"
    assert item["checks"] == ["compact.gateway-measured-effect"] and item["checks"][0] in report["checks"]
    ledger = next(r for r in rows("requirements") if r["id"] == item["id"])
    assert ledger["checks"] == item["checks"][0] and ledger["reason"] == item["reason"]
    assert report["claim"]["automatedMustPassed"] and not report["claim"]["claimable"]
    assert item["id"] in report["claim"]["needsReview"]


@pytest.mark.parametrize("mode", ["verified", "control"])
def test_programs_stop_before_the_next_instrument_and_preserve_the_child_failure(mode):
    required = mode == "verified"
    reports = []
    for route in ("python", "node", "node-tools"):
        run = record(f"filter-program-{mode}-{route}")
        assert run.pop("route") == route
        reports.append(run)
    assert reports[0] == reports[1] == reports[2]
    lab = reports[0]
    assert lab["simulated"] and lab["deviceCount"] == 24 and lab["requireVerified"] is required
    assert lab["calls"] == {"bhms_find": 1, "bhms_describe": 13 if required else 12, "bhms_lease": 2,
                            "bhms_run_program": 24}
    direct = record("filter-checked-python")
    assert lab["filterDigest"] == direct["filterDigest"] and lab["spectra"] == 3
    assert sum(len(r["history"]) for r in lab["rows"]) == (141 if required else 240)
    assert sum(r["verificationReads"] for r in lab["rows"]) == (82 if required else 118)
    assert sum(len(r["commands"]) for r in lab["rows"]) == (42 if required else 60)
    assert sum(len(r["acquired"]) for r in lab["rows"]) == (33 if required else 60)
    for i, (r, baseline) in enumerate(zip(lab["rows"], direct["rows"], strict=True)):
        assert r["case"] == baseline["case"] and r["replayed"]
        stopped = required and i >= 3
        assert r["commands"][:3] == baseline["commands"][:3]
        assert r["commands"][3:] == ([] if stopped else [[6000, 6000, 1], [6500, 6500, 1]])
        assert r["history"] == list(range(9 if stopped else 20))
        assert r["state"] == ("failed" if stopped else "completed")
        assert r["effect"] == ("verified" if i < 3 else "unverified")
        assert r["error"] == ("UNVERIFIED" if stopped else None)
        assert r["center"] == {"state": r["state"], "effect": r["effect"], "error": r["error"],
                               "mayHaveActed": True if stopped else None}
        expected = [["completed", "verified"]] * len(r["commands"])
        expected[2] = [r["state"], r["effect"]]
        assert r["children"] == expected
        assert r["verificationReads"] == 2 * (len(expected) - int(i == 11))
        acquired = r["commands"][:2] if stopped else r["commands"]
        assert r["acquired"] == [[actual / 10, bool(lock)] for _, actual, lock in acquired]
        assert r["badSamples"] == sum(not lock or abs(target - actual) > 5 for target, actual, lock in acquired)
        assert r["unverifiedSamples"] == sum(s[1] != "verified" for s in expected[:len(acquired)])
        assert r["minimumNm"] == (550 if i < 3 else None)
        if stopped:
            assert r["readings"] == []
        else:
            assert r["readings"] == [[target / 10, (200 + min(700, abs(actual - 5500))) / 1000 if lock else 0]
                                     for target, actual, lock in acquired]
    assert sum(r["unverifiedSamples"] for r in lab["rows"]) == lab["unverifiedSamples"] == (0 if required else 9)
    assert sum(r["badSamples"] for r in lab["rows"]) == lab["badSamples"] == (0 if required else 6)


@pytest.mark.parametrize("snapshot,extra", [("verified-step-profiles", 0), ("program-binding-profiles", 1),
                                              ("program-unit-profiles", 2)])
def test_verified_program_checks_cover_both_servers_and_the_gateway(snapshot, extra):
    reports = record(snapshot)
    assert set(reports) == {"python", "typescript", "unix", "gateway"}
    assert reports["python"]["checks"] == reports["typescript"]["checks"]
    assert reports["python"]["requirements"] == reports["typescript"]["requirements"]
    for name, report in reports.items():
        ledger = rows(f"{name}-requirements" if name in ("python", "typescript") else "requirements")
        assert report["strict"] and report["seed"] == 7 and not report["allowUnproven"]
        if extra == 2:
            assert report["schemaDigest"] == UNIT_SCHEMA
            assert "programs.observation-units" in report["checks"]["passed"]
            units = {r["id"] for r in ledger if "programs.observation-units" in r["checks"].split()}
            assert units == {"BHMS-PRG-001", "BHMS-PRG-005", "BHMS-PRG-010"}
            assert units.issubset(report["requirements"]["passed"])
        elif extra == 1:
            assert report["schemaDigest"] == "sha256:3d8eb2cd52ad32059e3ec7a49824d7f56e66f3e50ed7d45963849b1879b81c4d"
        if extra:
            assert "programs.reviewed-descriptions" in report["checks"]["passed"]
            pins = {r["id"] for r in ledger if "programs.reviewed-descriptions" in r["checks"].split()}
            assert pins == {"BHMS-PRG-001", "BHMS-PRG-007", "BHMS-PRG-022", "BHMS-PRG-025"}
            assert pins.issubset(report["requirements"]["passed"])
        else:
            assert report["schemaDigest"] == "sha256:307d941f3c28b3e5b7ddebebfedd603fc840dd7355f5b8808846ae3c97ea8ec3"
        assert report["protocolVersion"] == "2027-01-15"
        assert report["summary"]["failed"] == report["summary"]["mustUnproven"] == 0
        assert all(p["automatedMustPassed"] and not p["claimable"] for p in report["claims"].values())
        assert "programs.verified-step" in report["checks"]["passed"]
        assert len(report["checks"]["passed"]) == {"unix": 102, "gateway": 124}.get(name, 101) + extra
        ids = {r["id"] for r in ledger if "programs.verified-step" in r["checks"].split()}
        assert ids == {"BHMS-PRG-001", "BHMS-PRG-010", "BHMS-PRG-011"}
        assert ids.issubset(report["requirements"]["passed"])
        if name != "unix":
            expected = {r["id"]: r["status"] for r in ledger if name != "gateway" or r["target"] == "gateway"}
            assert {i: status for status, items in report["requirements"].items() for i in items} == expected


@pytest.mark.parametrize("mode", ["control", "checked", "reviewed"])
def test_registered_program_rechecks_each_device_before_acquiring_a_sample(mode):
    pinned = mode == "reviewed"
    python = record(f"program-description-{mode}-python")
    node = record(f"program-description-{mode}-node")
    assert python.pop("route") == "python" and node.pop("route") == "node" and python == node
    assert python["simulated"] and python["pinned"] is pinned
    assert len(python["records"]) == len({r["program"] for r in python["records"]}) == 12
    control = record("program-description-control-python")
    wrong = 0
    for i, item in enumerate(python["records"]):
        slot = f"station{i:02d}"
        assert item["slot"] == slot and item["replayed"]
        assert item["referenceUw"] == 120 + i * 10
        assert set(item["reviewed"]) == set(item["actual"]) == {f"meter/{slot}", f"lamp/{slot}"}
        assert all(re.fullmatch("sha256:[a-f0-9]{64}", h) for h in [item["program"], *item["actual"].values(),
                                                                    *item["reviewed"].values()])
        if pinned:
            previous = control["records"][i]
            assert previous["program"] != item["program"]
            assert previous["reviewed"] == item["reviewed"] and previous["actual"] == item["actual"]
        changed = [key for key in item["reviewed"] if item["reviewed"][key] != item["actual"][key]]
        assert changed == item["changed"] == ([], [f"meter/{slot}"], [f"lamp/{slot}"])[i % 3]
        if mode == "checked":
            assert item["program"] == control["records"][i]["program"]
        if mode != "control" and changed:
            assert item["error"] == ("STALE" if pinned else "UNIT_MISMATCH")
            assert item["field"] == (f"program.descriptionDigests.{changed[0]}" if pinned else "program.steps[1].arguments.level")
            assert item["mayHaveActed"] is False and not item["preflight"] and item["effect"] is None
            assert not item["trace"]
            continue
        assert item["preflight"] and item["error"] is None and item["effect"] == "verified"
        sample, emission, monitor = item["trace"]
        assert [sample[0], emission[0], monitor[0]] == ["sample", "emit", "monitor"]
        assert sample[2] == ("mW" if i % 3 == 1 else "uW")
        assert monitor[2] == ("nW" if i % 3 == 2 else "uW")
        assert sample[1] == monitor[1] and emission[2] == "uW"
        assert sample[1] * (1000 if sample[2] == "mW" else 1) == pytest.approx(item["referenceUw"])
        assert monitor[1] / (1000 if monitor[2] == "nW" else 1) == pytest.approx(emission[1])
        ratio = emission[1] / item["referenceUw"]
        assert ratio == pytest.approx(.001 if changed else 1)
        wrong += int(ratio != 1)
    assert wrong == python["mismatches"] == (8 if mode == "control" else 0)


@pytest.mark.parametrize("version", ["original", "exact"])
def test_modbus_programs_only_sample_on_the_right_register_evidence(version):
    python = record(f"modbus-{version}-python")
    node = record(f"modbus-{version}-node")
    assert python.pop("gateway") == "python" and node.pop("gateway") == "node"
    assert python == node and python["simulated"] is True
    rows = python["records"]
    assert set(rows) == {f"s{i:02d}" for i in range(1, 13)}
    cases = {r["case"]: r for r in rows.values()}
    exact = version == "exact"
    final = {"match": 20, "adjacent-high": 21, "adjacent-low": 19, "between": 12 if exact else 20,
             "wrong-value": 20, "wrong-address": 20, "wrong-tid": 20, "wrong-function": 20,
             "refused": 12, "lost-on-target": 20, "lost-adjacent": 19, "lost-far": 16}
    assert set(cases) == set(final)
    discrepancies = {}
    for case, ticks in final.items():
        row = cases[case]
        assert row["incrementMs"] == (.5 if exact else None)
        assert row["targetMs"] == (10.25 if case == "between" else 10)
        assert row["finalTicks"] == ticks
        assert row["writes"] == ([] if exact and case == "between" else [20])
        if row["samples"]:
            assert row["samples"] == [ticks] and row["photons"] == ticks * 50
            if ticks / 2 != row["targetMs"]:
                discrepancies[case] = (ticks / 2, row["photons"])
        else:
            assert row["photons"] is None
        if exact and case == "between":
            assert row["state"] == "refused" and row["code"] == "INVALID_ARGUMENT"
            assert row["initialAction"] is row["afterReconcile"] is None
        elif case == "refused" or (exact and case.startswith("adjacent-")):
            assert row["state"] == "failed" and row["code"] == "DEVICE_FAULT" and not row["samples"]
            assert row["initialAction"] == row["afterReconcile"] == ["failed", "none" if case == "refused" else "unknown"]
        elif case.startswith("lost-") or (exact and case.startswith("wrong-")):
            assert row["state"] == "unknown" and not row["samples"] and row["initialAction"] == ["unknown", "unknown"]
            settled = ticks == 20 and case != "wrong-function" or (not exact and case == "lost-adjacent")
            assert row["afterReconcile"] == (["completed", "unverified"] if settled else ["unknown", "unknown"])
        else:
            assert row["state"] == "completed" and row["samples"] and row["code"] is None
            assert row["initialAction"] == row["afterReconcile"] == ["completed", "unverified"]
    assert sum(len(r["samples"]) for r in cases.values()) == (1 if exact else 8)
    assert discrepancies == ({} if exact else {"adjacent-high": (10.5, 1050), "adjacent-low": (9.5, 950),
                                                "between": (10.0, 1000)})


def test_calibration_programs_check_units_and_independent_measurements():
    report = record("calibration-units")
    rows = report["records"]
    assert report["simulated"] is True and set(rows) == {f"s{i:02d}" for i in range(16)}
    targets = [130, 2.5, 0, 77, .015, 50, 200, .2, 90, .043]
    for i, goal in enumerate(targets):
        row = rows[f"s{i:02d}"]
        assert (row["case"], row["state"], row["effect"], row["error"]) == ("match", "completed", "verified", None)
        reference = [.13, 2500, 32, 25, 15, .05, .2, 20, 1.5, 43][i]
        assert row["result"] == {"goal": goal, "response": reference}
        assert row["trace"] == [["sample", reference], ["set", goal], ["feedback", goal], ["meter", reference]]
    for r in rows.values():
        assert r["units"][0] != r["units"][1] and r["control"] == "UNIT_MISMATCH"
        assert r["replayed"] == (r["state"] != "refused")
    for i, (reason, code, effect, count) in enumerate([
        ("limit", "OUT_OF_RANGE", "none", 1), ("invalid", "STALE", "none", 1), ("stale", "STALE", "none", 1),
        ("feedback", "UNVERIFIED", "unverified", 3), ("meter", "STALE", "verified", 4),
        ("dimension", "UNIT_MISMATCH", None, 0)
    ], 10):
        row = rows[f"s{i:02d}"]
        assert row["state"] == ("refused" if reason == "dimension" else "failed")
        assert (row["case"], row["error"], row["effect"]) == (reason, code, effect)
        assert [e[0] for e in row["trace"]] == ["sample", "set", "feedback", "meter"][:count]
    assert rows["s13"]["trace"][-1] == ["feedback", 161]
    assert rows["s14"]["trace"][-1] == ["meter", 1.17]


def test_local_model_calibration_programs_and_observed_samples():
    rows = record("unit-agent")
    cases = {"s00": (.13, "uW", 130), "s02": (32, "Cel", 0), "s03": (25, "[degF]", 77)}
    modes = ("plain", "guided", "recovery", "example", "corrected", "direct")
    keys = [(r["mode"], r["gateway"], r["slot"]) for r in rows]
    assert keys == list(product(modes, ("python", "node"), cases))
    pilot = record("unit-agent-pilot")
    assert [r["reported"] for r in pilot] == ["130 uW", "0 Cel", None]
    assert Counter(r["stopped"] for r in rows) == {"verified": 8, "incomplete": 14, "invalid_response": 14}
    for row in rows:
        if row["slot"] == "s03" and row["mode"] == "direct":
            rejected, accepted = [c for c in row["calls"] if c["tool"] == "bhms_run_program"]
            assert rejected["withheld"] and "cannot be chained" in rejected["reason"]
            assert [s["convertTo"] for s in rejected["args"]["program"]["steps"][1:]] == ["Cel", "[degF]"]
            assert not accepted["withheld"] and row["reported"] == "77 [degF]"
        elif row["slot"] == "s02" and row["mode"] in ("example", "corrected", "direct"):
            assert row["reported"] == "0 Cel"
        else:
            assert row["reported"] is None
    for row in rows + pilot:
        assert row["seed"] == 7 and row["model"] == "qwen3:4b-instruct-2507-q4_K_M"
        assert row["digest"] == "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
        source, unit, expected = cases[row["slot"]]
        target = "reference/" + row["slot"]
        assert target not in row["task"]
        measured = found = described = False
        for call in row["calls"]:
            if call["withheld"]:
                assert call["code"] == "PRECONDITION_FAILED" and (row in pilot or call["reason"])
                assert "state" not in call and "result" not in call
                continue
            if call["tool"] == "bhms_find":
                found |= (row in pilot or call.get("found", False) and call["matches"] > 0)
            elif call["tool"] == "bhms_describe":
                described |= call["args"].get("device_id") == target and "code" not in call
            else:
                assert call["tool"] == "bhms_run_program" and found and described and not measured
                args = call["args"]
                assert args["operation_key"] and "finally" not in args["program"]
                read, convert = args["program"]["steps"]
                assert read["kind"] == "read" and read["deviceId"] == target
                assert read["property"] == "sample" and read["fresh"] is True
                assert convert["kind"] == "let" and convert["expr"] == "${" + read["saveAs"] + "}"
                assert convert["convertTo"] == unit
                assert list(args["program"]["output"].values()) == ["${" + convert["saveAs"] + "}"]
                assert (row in pilot or call["state"] == "completed") and list(call["result"].values()) == [expected]
                measured = True
        assert (row["stopped"] == "verified") == measured
        assert row["reported"] == (f"{expected} {unit}" if measured else None)
        assert row["trace"] == ([["sample", source]] if measured else [])


@pytest.mark.parametrize("method", ["listed", "ranked"])
def test_model_channel_selections_before_and_after_ranking(method):
    reports = [record(f"measurement-{method}-{gateway}") for gateway in ("python", "node")]
    assert reports[0]["records"] == reports[1]["records"]
    ranked = method == "ranked"
    for gateway, result in zip(("python", "node"), reports, strict=True):
        assert result["simulated"] and result["gateway"] == gateway and result["ranked"] == ranked
        assert result["pages"] == [6] * 8 and result["seed"] == 7
        assert result["digest"] == record("unit-agent")[0]["digest"]
    trials = reports[0]["records"]
    assert len(trials) == 19 and len({r["task"] for r in trials}) == 19
    assert [r["task"] for r in trials[:3]] == [r["task"] for r in record("unit-agent")[:3]]
    cases = [
        (0, .13, 130, "uW"), (2, 32, 0, "Cel"), (3, 25, 77, "[degF]"), (1, 2500, 2.5, "ms"),
        (4, 15, .015, "m"), (5, .05, 50, "Hz"), (6, .2, 200, "mV"), (7, 20, .2, "1"),
        (8, 1.5, 90, "s"), (9, 43, .043, "uA"),
    ]
    requested = [[c] for c in cases] + [[cases[6], cases[9]], [(3, 25, 25, "Cel"), cases[2]]]
    for index, (row, fields) in enumerate(zip(trials[:12], requested, strict=True)):
        if not ranked and index in (3, 9, 11):
            assert row["outcome"] == "withheld" and not row["trace"]
            assert all(c["device"].startswith("meter/") for c in row["selection"])
            continue
        assert row["outcome"] == "verified" and row["state"] == "completed" and row["replayed"]
        assert row["report"] == [[v, u] for _, _, v, u in fields]
        assert row["selection"] == [{"device": f"reference/s{i:02d}", "property": "sample", "unit": u}
                                    for i, _, _, u in fields]
        assert row["trace"] == {f"s{i:02d}": [["sample", raw]] for i, raw, _, _ in fields}
    for row, inputs in zip(trials[12:15], [{"s11": .14}, {"s12": .15}, {"s06": .2, "s11": .14}], strict=True):
        assert row["outcome"] == "rejected" and row["state"] == "failed" and row["code"] == "STALE"
        assert row["replayed"] and row["trace"] == {s: [["sample", v]] for s, v in inputs.items()}
    assert all("report" not in r for r in trials if r["outcome"] != "verified")
    assert [r["outcome"] for r in trials[15:]] == (["withheld", "abstained", "abstained", "abstained"] if ranked
                                                       else ["withheld", "abstained", "invalid", "withheld"])
    assert all(not row["trace"] and "state" not in row for row in trials[15:])


def test_model_selected_ports_are_checked_against_the_station_revision():
    data = record("measurement-splitters")
    assert data["simulated"] and data["digest"] == record("unit-agent")[0]["digest"]
    rows = data["python"]
    assert rows == data["node"] and len(rows) == 9
    for row, percent in zip(rows[:4], [65, 60, 80, 40], strict=True):
        assert row["outcome"] == "verified" and not row["changes"]
        assert row["percent"] == percent == row["output"] * 100 / row["input"]
        assert [s for s, _ in row["trace"]] == ["revision", "selected_port", "revision"] * 2 + [
            "input_power", row["port"], "revision", "selected_port", "revision"]
        assert [v for p, v in row["trace"] if p == "revision"] == ["r0"] * 6
        assert [v * 1000 for p, v in row["trace"] if p in ("input_power", row["port"])] == [row["input"], row["output"]]
    assert [r["outcome"] for r in rows[4:]] == [
        "changed-at-selection", "changed-before", "changed-during", "changed-during", "failed"]
    for row in rows[4:]:
        assert "percent" not in row and "input" not in row and "output" not in row
    for row in rows:
        if "selection" in row:
            assert [s["property"] for s in row["selection"]] == ["input_power", row["port"]]
            assert [s["unit"] for s in row["selection"]] == ["uW", "uW"]
    assert all("state" not in row for row in rows[4:6])
    for row in rows[6:8]:
        assert row["state"] == "completed" and row["trace"][-1][1] != row["revision"]
    restored = rows[7]
    assert restored["changes"] == [[7, 1, 110, "right"], [8, 2, 220, "right"]]
    assert restored["trace"][6:8] == [["input_power", 220], ["right", 44]]
    assert rows[-1]["error"] == "STALE" and rows[-1]["trace"][-1] == ["input_power", None]


def stop_cases(tag, modes):
    data = record("stop-fanout-" + tag)
    assert data["simulated"] and data["limits"] == {"zero": 0, "small": 40, "medium": 300, "large": 12000}
    hosts = ["python", "node"]
    keys = [(row["gateway"], row["tools"], row["mode"]) for row in data["records"]]
    assert Counter(keys) == Counter(product(hosts, hosts, modes))
    return data["records"]


def test_stop_fanout_controls_retain_dispatch_and_report_disagreements():
    for row in stop_cases("control", ["mixed", "pair", "all"]):
        total, ran = {"mixed": (8, 2), "pair": (2, 2), "all": (48, 12)}[row["mode"]]
        assert row["error"] and len(row["outcomes"]) == total
        assert len(row["handlers"]) == ran and all(key.startswith("large/") for key in row["handlers"])
        assert set(row["handlers"]) == {key for key, state in row["outcomes"].items() if state == "confirmed"}
        assert all(wait == [5000] for wait in row["waits"].values())
        if row["mode"] == "pair":
            assert "Incomplete stop" in row["summary"]
    for row in stop_cases("rack-control", ["rack"]):
        assert not row["handlers"] and not row["batches"]
        assert Counter(row["outcomes"].values()) == {"failed": 260}
    for mode in ("partial", "nested"):
        for row in stop_cases(mode + "-control", [mode]):
            extra = mode == "partial" or row["gateway"] == "python"
            assert not row["error"] and len(row["outcomes"]) == 3
            assert ("large/table0" in row["handlers"]) == extra
            assert len(row["handlers"]) == 3 + int(extra)


def test_stop_fanout_matrix_checks_real_handler_counts_scope_and_late_evidence():
    modes = "mixed pair all rack chain scoped damaged partial legacy nested".split()
    waits = {"zero": [0], "small": [40], "medium": [300], "large": [5000]}
    for row in stop_cases("matrix", modes):
        mode = row["mode"]
        large = mode in ("rack", "chain")
        slow = mode in ("mixed", "all")
        assert row["devices"] == (260 if large else 48)
        assert "Incomplete stop" not in row["summary"] and len(row["summary"]) <= 200
        count = 130 if large else {"mixed": 1, "pair": 1, "damaged": 2, "partial": 2, "nested": 2, "legacy": 2}.get(mode, 6)
        wanted = {f"{ns}/{part}{i}" for ns in (waits if slow else ["large"])
                  for i in range(count) for part in ("carriage", "table")}
        if mode in ("partial", "nested", "legacy"):
            wanted.remove("large/table0")
        expected = {key: "confirmed" for key in wanted}
        errors = {}
        if mode == "nested":
            expected = {key.replace("large/", "large/inner/"): "confirmed" for key in wanted}
        if mode == "legacy":
            wanted.remove("large/carriage0")
            expected["large/carriage0"] = "failed"
            errors["large/carriage0"] = ["UNSUPPORTED", False]
        if mode == "damaged":
            for key in ("large/carriage1", "large/table0"):
                expected[key] = "failed"
                errors[key] = ["DEVICE_UNAVAILABLE", True]
        if slow:
            expected["small/carriage0"] = "initiated"
        if mode in ("pair", "chain"):
            assert row["request"] == {"device_ids": ["large/carriage0"]}
        if large:
            assert sorted(row["batches"]) == ([4, 256] if mode == "rack" else [256])
        assert row["waits"] == (waits if slow else {"large": [5000] * (2 if mode in ("partial", "nested", "rack") else 1)})
        assert row["handlers"] == dict.fromkeys(wanted, 1)
        assert row["outcomes"] == expected and row["errors"] == errors
        assert row["later"] == ({"small/carriage0": ["initiated", "confirmed"]} if slow else {})
        assert row["error"] == (bool(errors) or (slow and row["tools"] == "node"))
        if errors or slow:
            assert "bhms_read" in row["summary"]
        if slow:
            assert "small/carriage0 initiated" in row["summary"]


@pytest.mark.parametrize("source", ["stop", "link"])
def test_interrupted_photometry_preserves_completed_exposures_and_refuses_new_work(source):
    reference = {"dark": 1, "blank": 1, "sample": 0, "control": 0}
    finished = dict.fromkeys(reference, 1)
    lux = {"dark": 5, "blank": 405, "sample": 255, "control": 105}
    trials = ([(phase, device) for phase, device in product(("live", "down"), ("sample", "control", "dark"))]
              + [("prior", "sample")] if source == "stop" else [("disconnected", "dark"), ("replaced", "dark")])
    for revision in ("control", "checked"):
        data = record(f"operator-{source}-{revision}")
        expected = {(gateway, phase, device) for gateway in ("node", "python") for phase, device in trials}
        assert data["simulated"] and len(data["records"]) == len(expected)
        for r in data["records"]:
            ns, phase, device = r["gateway"], r["phase"], r["meter"]
            expected.remove((ns, phase, device))
            assert r["before"] == reference and r["replayed"]
            assert r["server"] == ("node" if device == "sample" else "python")
            if source == "link":
                assert r["operatorOutcome"] is None and not r["stopHandlers"] and not r["stopEvents"]
            else:
                assert r["operatorOutcome"] == ("unsupported" if device == "dark" else "confirmed")
                assert r["stopHandlers"] == ({} if device == "dark" else {device: 1})
                if revision == "checked" and phase != "prior":
                    assert r["stopEvents"] == (["unsupported"] if device == "dark" else ["initiated", "confirmed"])
            interrupted = phase != "prior" and (revision == "checked" or (source == "link" and ns == "node"))
            assert r["after"] == (reference if interrupted else finished)
            assert r["children"] == sum(r["after"].values()) and r["steps"] == (5 if interrupted else 11)
            assert r["result"] == (None if interrupted else lux)
            assert r["stopHistory"] == (interrupted and phase != "down")
            if interrupted and phase == "down":
                assert r["state"] == "failed" and r["error"] == "INTERNAL" and r["mayHaveActed"]
            else:
                assert r["state"] == ("canceled" if interrupted else "completed") and r["error"] is None
        assert not expected


@pytest.mark.parametrize("epoch", [False, True])
def test_relay_history_blocks_only_affected_photometry_runs(epoch):
    initial = {"dark": 1, "blank": 1, "sample": 0, "control": 0}
    lux = {"dark": 5, "blank": 405, "sample": 255, "control": 105}
    modes = (["epoch", "savedEpoch", "spareEpoch"] if epoch else
             ["lost", "spare", "stop", "restore", "both", "gap", "returned", "quiet", "quietGap", "spareGap"])
    for revision in ("control", "checked"):
        report = record(("relay-epoch-" if epoch else "relay-") + revision)
        expected = {(lab, rack, mode) for lab, rack, mode in product(("python", "node"), ("python", "node", "static"), modes)
                    if (rack, mode) != ("static", "returned")}
        assert report["simulated"] and len(report["records"]) == len(expected)
        extra = 0
        for row in report["records"]:
            lab, rack, mode = row["lab"], row["rack"], row["mode"]
            expected.remove((lab, rack, mode))
            assert row["before"] == initial and row["replayed"]
            direct = mode in ("stop", "both", "quiet", "gap", "quietGap")
            assert row["callbacks"] == (["control"] if direct else [])
            unaffected = mode in ("spare", "spareGap", "restore", "spareEpoch")
            state = "completed" if unaffected else "canceled" if mode in ("stop", "lost", "epoch") else "failed"
            if revision == "control" and not unaffected:
                if mode in ("lost", "returned", "epoch", "savedEpoch"):
                    state = "completed"
                elif mode in ("both", "quiet", "gap", "quietGap"):
                    if rack == "static" or (rack == "python" and mode != "both"):
                        state = "completed"
            partial = revision == "control" and mode in ("gap", "quietGap") and lab == "python" and rack == "node"
            counts = dict(initial, sample=int(state == "completed" or partial), control=int(state == "completed"))
            assert row["after"] == counts and row["children"] == sum(counts.values())
            assert row["steps"] == (8 if partial else 11 if state == "completed" else 5)
            assert row["state"] == state
            assert row["error"] == ("DEVICE_UNAVAILABLE" if partial else "INTERNAL" if state == "failed" else None)
            assert row["result"] == (lux if state == "completed" else None)
            if not unaffected:
                extra += row["after"]["sample"] + row["after"]["control"]
        assert not expected
        assert extra == (0 if revision == "checked" else 24 if epoch else 50)


def test_measurement_quality_on_five_wire_targets():
    reports = record("quality-profiles")
    assert set(reports) == {"python", "typescript", "unix", "gateway", "tsgateway"}
    for name, report in reports.items():
        gateway = name.endswith("gateway")
        assert report["strict"] and report["seed"] == 7 and report["devices"] == "simulated"
        assert report["schemaDigest"] == record("profile-evidence")["gateway"]["schemaDigest"]
        assert report["protocolVersion"] == "2027-01-15" and report["implementation"]["commit"] == "unknown"
        assert not any(report["claimable"].values()) and report["requirements"]["mustUnproven"] == 0
        assert report["check"] == "programs.measurement-quality" and report["status"] == "passed"
        assert set(report["ids"]) == {"BHMS-PRG-001", "BHMS-PRG-005", "BHMS-PRG-010", "BHMS-PRG-011"}
        assert report["checks"] == ({"passed": 127, "skipped": 2, "not-applicable": 6} if gateway else
                                    {"passed": 105, "not-applicable": 7} if name == "unix" else
                                    {"passed": 104, "not-applicable": 8})
        ledger = rows("requirements" if gateway else f"{'python' if name == 'unix' else name}-requirements")
        assert {r["id"] for r in ledger if report["check"] in r["checks"].split() and r["status"] == "passed"} == set(report["ids"])


@pytest.mark.parametrize("snapshot", ["original", "plain", "guarded"])
def test_measurement_gate_keeps_bad_references_out_of_source_commands(snapshot):
    report = record("quality-" + snapshot)
    guarded = snapshot == "guarded"
    assert report["simulated"] and report["guarded"] is guarded
    cases = report["records"]
    assert len(cases) == 16
    assert [r["flags"] for r in cases] == [
        {"quality": "valid"}, {"valid": True}, {"quality": "valid", "valid": True},
        {"quality": "stale"}, {"quality": "invalid"}, {"quality": "unknown"}, {"valid": False},
        {"quality": "invalid", "valid": True}, {"quality": "valid", "valid": False},
        {"quality": "ok"}, {"valid": 1}, {"valid": "true"}, {},
        {"quality": "valid"}, {"quality": "stale"}, {"quality": "invalid"}]
    assert type(cases[10]["flags"]["valid"]) is int
    for i, row in enumerate(cases):
        read = i >= 13
        usable = i in (0, 1, 2, 13)
        advanced = usable or (not guarded and i != 15)
        assert row["replayed"] and row["children"] == int(not read) + int(advanced)
        assert row["warning"] is (None if read else snapshot != "original" and 3 <= i <= 11)
        expected = ["read" if read else "expose"]
        if advanced:
            expected += [f"set {30 + i}", "measure"]
            assert row["state"] == "completed" and row["error"] is row["acted"] is None
        else:
            assert row["state"] == "failed" and row["acted"] is (not read)
            assert row["error"] == ("STALE" if guarded else "INVALID_ARGUMENT")
        assert row["trace"] == expected


@pytest.mark.parametrize("revision", ["original", "checked"])
def test_compact_timing_does_not_confuse_age_at_transmission_with_age_on_arrival(revision):
    report = record("compact-timing-" + revision)
    assert report["simulated"] and len(report["records"]) == 14
    checked = revision == "checked"
    modes = ("delayed", "after", "reverse", "lost", "on_time", "late", "retry")
    for i, item in enumerate(report["records"]):
        mode = modes[i // 2]
        old = 220 + i
        expected = 740 + i if mode in ("after", "reverse") else old
        assert item["mode"] == mode and item["batch"] is bool(i % 2) and item["actual"] == expected
        if i < 8:
            newer = checked and mode in ("after", "reverse")
            assert item["retained"] == dict(value=expected if newer else old, sequence=4 if newer else 3,
                                            bounded=not checked or newer)
            assert item["requests"] == ({"reverse": 0, "lost": 2}.get(mode, 1) if checked else 0)
        else:
            assert item["retained"] is None and item["requests"] == (2 if mode == "retry" else 1)
        if checked and mode == "on_time":
            result = ("applied", 1, expected)
        elif i >= 8 or (checked and mode == "lost"):
            result = ("STALE", None, 0)
        else:
            result = ("applied", 4, expected) if checked else ("applied", 3, old)
        assert (item["outcome"], item["selected"], item["copied"]) == result


@pytest.mark.parametrize("guarded", [False, True])
def test_saved_measurements_after_a_wait(guarded):
    report = record("sample-age-guarded" if guarded else "sample-age-plain")
    assert report["simulated"] and report["guarded"] is guarded and report["limitMs"] == 250
    cases = list(product(["read", "waitUntil"], [0, 25, 425, 600]))
    for i, ((step, pause), row) in enumerate(zip(cases, report["records"], strict=True)):
        assert (row["step"], row["pauseMs"]) == (step, pause) and row["replayed"]
        if guarded and pause > 250:
            assert (row["state"], row["error"], row["acted"]) == ("failed", "STALE", False)
            assert row["trace"] == ["read"] and row["children"] == 0
        else:
            assert row["state"] == "completed" and row["error"] is None and row["acted"] is None
            assert row["trace"] == ["read", f"set {30 + i}", "measure"] and row["children"] == 1


def test_readiness_during_admission_charges_the_saved_sample():
    report = record("sample-admission")
    assert report["simulated"] and report["limitMs"] == 250
    expected = [
        dict(delayMs=10, state="completed", error=None, acted=None, trace=["reference", "check", "set 40", "measure"],
             children=1, replayed=True),
        dict(delayMs=450, state="failed", error="DEADLINE_EXCEEDED", acted=False, trace=["reference", "check"],
             children=0, replayed=True),
    ]
    assert report["results"] == {"node": expected, "python": expected}
