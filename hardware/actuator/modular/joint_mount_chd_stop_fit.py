"""Check observed delayed-stop transforms against the manufactured socket and arbor."""

from pathlib import Path
from hashlib import sha256
import json
import cadquery as cq
import numpy as np
from cad import location
from pickup_dimensions import HEIGHT

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "generated/post-mount/chd-20/simulation/13000/engaged-stops"
CAD = ROOT / "workcell/direct_access/mechanical"


def inspect_step(cases, destination):
    socket, arbor = [
        cq.importers.importStep(str(CAD / (k + ".step"))).val()
        for k in ("pickup", "arbor")
    ]
    rows = []
    for case, witnesses in cases.items():
        for witness in witnesses:
            tool = socket.moved(location(np.asarray(witness["tool_to_station"])))
            rotated = arbor.rotate((0, 0, HEIGHT), (1, 0, HEIGHT), witness["roll_deg"])
            for offset in (-0.15, 0, 0.15):
                shaft = rotated.translate((offset, 0, 0))
                rows.append(
                    dict(
                        case=case,
                        time_s=witness["time_s"],
                        end_float_mm=offset,
                        analytic_floor_margin_mm=witness["floor_bound_mm"],
                        minimum_distance_mm=tool.distance(shaft),
                        intersection_mm3=tool.intersect(shaft).Volume(),
                    )
                )
    out = dict(
        manufacturing_sha256={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in [CAD / "pickup.step", CAD / "arbor.step"]
        },
        observations=rows,
    )
    destination.write_text(json.dumps(out, indent=2) + "\n")
    for case in cases:
        selected = [r for r in rows if r["case"] == case]
        print(
            case,
            len(selected),
            min(r["minimum_distance_mm"] for r in selected),
            max(r["intersection_mm3"] for r in selected),
        )


def run(*, relay=False, watchdog=False):
    if watchdog:
        folder = DEST / "independent-watchdog/registered"
        cases = {}
        for name in ("receiver-stall", "common-clock-stall", "timer-omitted"):
            result = json.loads((folder / name / "result.json").read_bytes())
            cases[name] = result["integration"]["result"]["cad_witnesses"]
        inspect_step(cases, folder / "socket-step.json")
        return

    names = (
        ("relay-receive-timer", "relay-origin-timer")
        if relay
        else ("nominal", "stale-command", "command-expiry")
    )
    cases = {}
    for name in names:
        run = json.loads((DEST / name / "result.json").read_bytes())
        cases[name] = run["integration"]["result"]["cad_witnesses"]
    if relay:
        window = json.loads((DEST / "delay-window.json").read_bytes())
        for case in window["cases"]:
            for run in case["drive_replays"]:
                if run["step_ms"] == 1 and run["delay_ms"] in case["loaded_edge_ms"]:
                    key = f"operation-{case['operation']}-delay-{run['delay_ms']}"
                    cases[key] = run["cad_witnesses"]
    inspect_step(cases, DEST / ("relay-step-fit.json" if relay else "step-fit.json"))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--relay", action="store_true")
    group.add_argument("--watchdog", action="store_true")
    args = parser.parse_args()
    run(relay=args.relay, watchdog=args.watchdog)
