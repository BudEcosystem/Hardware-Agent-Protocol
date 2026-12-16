"""Check the retained cassette run against raw frames, shelf bodies and the real hub drop."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

from .condenser_check import field_evidence

HERE = Path(__file__).resolve().parent
BASE = HERE / "review/retained"


def replay():
    path = BASE / "session.zip"
    with ZipFile(path) as archive, tempfile.TemporaryDirectory() as tmp:

        def read(name):
            return json.loads(archive.read(name + ".json"))

        load, stow = read("load"), read("return")
        assert (load["revision"], stow["revision"]) == (1, 2)
        assert load["pickup_revision"] == stow["pickup_revision"] == 1
        assert load["stage"] == "ruled-reference" and stow["stage"] == ""
        assert not load["uncertain"] and not stow["uncertain"]
        before, during, after = (read(k) for k in ("before", "on-stage", "after"))
        labels = stow["registered_slots"]
        assert len(labels) == len(set(labels)) == 6
        for s in (before, during, after):
            assert [g["uid"] for g in s["glass"]] == labels and not s["incidents"]
            assert [g["shelf"] for g in s["glass"][1:]] == list(range(2, 7))
        assert before["glass"][0]["shelf"] == after["glass"][0]["shelf"] == 1
        assert during["glass"][0]["holders"] == ["stage-clip"]
        assert after["glass"][0]["holders"] == ["rack-tooth"]
        assert stow["slots"] == labels
        actions = read("outputs")
        gate = [a for a in actions if a["action"] in ("GATE_OPEN", "GATE_CLOSE")]
        assert [a["action"] for a in gate] == ["GATE_OPEN", "GATE_CLOSE"] * 2
        assert all((a["x"], a["y"]) == (-80.0, -144.0) for a in gate)
        assert [q["gripped"] for q in gate] == [labels[0], None, None, labels[0]]
        events = [json.loads(l) for l in archive.read("events.jsonl").splitlines()]
        observed = read("exposures")
        field = read("field")
        pose = {s["sha256"]: observed[s["frame_id"]] for s in field["samples"]}
        assert all(
            e["on_stage"] == [labels[0]] and not e["flat"] for e in pose.values()
        )
        images, positions, selection = field_evidence(archive, tmp, field, events, pose)
        witnesses = [e["loader_phase"] for e in events if "loader_phase" in e]
        assert any(w["gate"] == "open" and w["jaw"] == "at grip" for w in witnesses)
    cut = json.loads((BASE / "interrupted.json").read_text())
    body = cut["settled"]["glass"][0]
    assert cut["inventory"]["uncertain"] and not cut["inventory"]["claim_ready"]
    assert cut["request"] != "completed" and cut["repeated"] != "completed"
    assert (
        body["spans_gate"]
        and "jaw-travel-bolt" in body["holders"]
        and not cut["settled"]["incidents"]
    )
    plant = json.loads((BASE / "plant.json").read_text())
    for name, expected in plant["sources"].items():
        assert sha256((HERE.parent / name).read_bytes()).hexdigest() == expected, name
    return dict(
        source="MCP and BHMS native simulation with six rigid glass bodies and synthetic ruled optics",
        shelf_identifiers=labels,
        gate_operations_at_seated_head=len(gate),
        original_sensor_frames=len(images),
        measured_positions=len(positions),
        confirmed_iris_percent=selection["iris_setting"],
        confirmed_condenser_mm=selection["condenser_setting"],
        final_revision=stow["revision"],
        interrupted_withdrawal_mm=round(-80.0 - body["xyz_mm"][0], 3),
        stopped_glass_holder=body["holders"],
        plant_scenarios=dict(Counter(r["case"] for r in plant["runs"])),
        archive_sha256=sha256(path.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    result = replay()
    proof = BASE / "session.json"
    if args.record:
        proof.write_text(json.dumps(result, indent=2) + "\n")
    else:
        assert json.loads(proof.read_text()) == result
    print(json.dumps(result, indent=2))
