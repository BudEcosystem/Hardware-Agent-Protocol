import json
from pathlib import Path
from xml.etree import ElementTree

import pytest

from index_gauge.line_corners import sweep
from index_gauge.line_monitor import Acquisition, Channel, decode
from index_gauge.line_replay import acquisition_budget, replay, transient
from index_gauge.line_failure_study import study

HERE = Path(__file__).resolve().parent


def test_swept_electrical_limits_and_nodal_agreement():
    report = sweep()
    assert report == json.loads((HERE / "results/line-corners.json").read_text())
    assert report["classification_failures"] == 0
    assert max(v["max_nodal_difference_v"] for v in report["states"].values()) < 2e-7
    assert {
        key: decode(Channel().sample("light", key))
        for key in ("open", "short_0V", "short_24V")
    } == dict.fromkeys(("open", "short_0V", "short_24V"), "fault")


@pytest.mark.parametrize(
    "site,beam", [(s, b) for s in ("A", "B") for b in ("web", "hole")]
)
def test_every_signal_opens_after_a_clean_read(site, beam):
    signals = {s: {b: "light" for b in ("web", "hole")} for s in ("A", "B")}
    acquisition = Acquisition()
    assert acquisition.read(signals, supervised=True)[0] == signals
    states, _ = acquisition.read(signals, supervised=True, broken=(site, beam))
    states[site][beam], observed = "light", states[site][beam]
    assert observed == "fault" and states == signals


@pytest.mark.parametrize(
    "name,valid,moves,count",
    [
        ("binary", True, 2, 0),
        ("healthy", True, 2, 252),
        ("open", False, 2, 252),
        ("early", False, 1, 168),
    ],
)
def test_real_operator_and_replayed_raw_channel_data(name, valid, moves, count):
    result = replay("line-claude-" + name)
    assert result["operator_report"]["passed"] is valid
    assert len(result["moves"]) == moves and result["adc_codes_replayed"] >= count
    assert result["optical_pose_valid"] is (name in ("healthy", "early"))


def test_passive_pcb_netlist_matches_both_circuits():
    doc = ElementTree.parse(HERE / "line_board/fab/netlist.xml")
    pins = {
        n.get("name"): {(p.get("ref"), p.get("pin")) for p in n.findall("node")}
        for n in doc.findall("nets/net")
    }
    assert pins == {
        "/LINE": {("J1", "1"), ("R1", "1"), ("R2", "1")},
        "/P2": {("J1", "2"), ("R1", "2"), ("R3", "1"), ("R5", "1")},
        "/P3": {("J1", "3"), ("R4", "2"), ("R3", "2"), ("R5", "2")},
        "/MID": {("R2", "2"), ("R4", "1")},
    }
    failure_study = study()
    assert failure_study["max_input_single_fault_v"] < 10
    assert failure_study["upper_rail_single_fault_corners"] == 4096
    assert failure_study["component_faults"]["Field.R2 open"]["light"][1] == "dark"
    assert failure_study["resistive_line_false_dark_ohms"][0] > 50
    for name, parts in (("field", 4), ("cabinet", 6)):
        fit = json.loads((HERE / "line_board/fit.json").read_text())[name]
        assert (
            fit["component_pairs_checked"] == parts * (parts - 1) // 2
            and not fit["component_overlaps_mm3"]
        )


def test_temporal_supervision_is_bounded():
    result = transient()
    assert result["false_stable_dark_samples_from_light"] == 0
    assert all(
        5 < delay < 16
        for delay in result["max_ms_until_rolling_window_loses_previous_state"].values()
    )

    budgets = acquisition_budget()
    assert budgets["curves"] == 2000
    clean = [
        row["window_ms"]
        for row in budgets["windows"]
        if not (row["false_accepts"] or row["false_rejections"])
    ]
    assert min(clean) == 100
