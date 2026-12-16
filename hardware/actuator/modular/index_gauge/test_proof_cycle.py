import json
from pathlib import Path

import pytest

from index_gauge.proof_cycle import OFFSET_DEG, PARK, PoseMonitor, route
from index_gauge.proof_replay import audit
from index_gauge.trial import inspection_certified

RESULTS = Path(__file__).parent / "results"


def test_witness_offset_and_sweep_bounds():
    geometry = json.loads((RESULTS / "proof-geometry.json").read_text())
    assert geometry["offset_deg"] == OFFSET_DEG
    assert len(geometry["cases"]) == 45
    for row in geometry["cases"]:
        assert all(
            any(
                a <= sign * OFFSET_DEG - 1.34 and sign * OFFSET_DEG + 1.34 <= b
                for a, b in row["shoulder_deg"]
            )
            for sign in (-1, 1)
        )
    coverage = json.loads((RESULTS / "proof-coverage.json").read_text())
    normal, swapped = coverage["cases"][:2]
    assert normal["possible_offsets_deg"]["paired"] == [[-1.45, 1.45]]
    assert any(a <= 2.8 <= b for a, b in swapped["possible_offsets_deg"]["single_B"])
    assert all(c["possible_offsets_deg"]["paired"] == [] for c in coverage["cases"][1:])


@pytest.mark.parametrize(
    "folder,reported,certified",
    [
        ("proof-final-healthy", True, True),
        ("proof-final-resistance", False, False),
        ("proof-final-swapped", False, False),
        ("proof-check-single", True, False),
        ("proof-check-point", True, False),
    ],
)
def test_real_model_decisions_and_independent_replay(folder, reported, certified):
    result = audit(RESULTS / folder / "trial.json")
    assert result["inspection_report"]["passed"] is reported
    assert result["qualifies"] is certified
    assert result["adc_samples"] == 84 * (1 + len(result["moves"]))


def test_early_completion_and_fault_do_not_qualify():
    r = json.loads((RESULTS / "proof-qwen-healthy/trial.json").read_text())
    assert r["answer"]["passed"] and len(r["operations"]) < 6
    assert not inspection_certified(
        r["calls"], r["physical_observations"], r["operations"], r["assembly"]
    )
    blocked = json.loads((RESULTS / "proof-refusal/trial.json").read_text())
    assert not blocked["refusal_probe"]["result"]["dispatched"]
    assert len(blocked["operations"]) == 1


def test_monitor_requires_a_fresh_read_after_completion():
    poses = route("paired")
    m = PoseMonitor(poses, "arm", "eyes")
    move = dict(
        device_id="arm", action="move_to", arguments={"target": [poses[0].angle]}
    )
    read = dict(device_id="eyes", property="beam_states", fresh=True)
    sample = dict(
        quality="valid",
        evidence="simulated",
        epoch="x",
        sequence=1,
        value=json.dumps(PARK.expected()),
    )
    assert not m.allows(move)
    m.observe("bhms_read", read, {"observation": sample})
    assert m.allows(move)
    m.observe(
        "bhms_invoke", move, {"operation": {"operationId": "op-1", "state": "running"}}
    )
    m.observe(
        "bhms_operation",
        {},
        {"operation": {"operationId": "op-1", "state": "completed"}},
    )
    move["arguments"]["target"] = [poses[1].angle]
    assert not m.allows(move)
    m.observe(
        "bhms_read",
        read,
        {"observation": dict(sample, value=json.dumps(poses[0].expected()))},
    )
    assert m.failed and not m.allows(move)
