"""Apply component faults to a network reconstructed from the fabrication netlist and BOM."""

import csv
import json
from itertools import product
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from index_gauge.line_monitor import decode, ADC_MAX, ADC_FS

HERE = Path(__file__).resolve().parent
BOARD = HERE / "line_board"


def network():
    nets = ElementTree.parse(BOARD / "fab/netlist.xml").findall("nets/net")
    pin_to_node = {
        (n.get("ref"), n.get("pin")): v.get("name")
        for v in nets
        for n in v.findall("node")
    }
    resistors = {}
    for row in csv.DictReader((BOARD / "assembly-bom.csv").read_text().splitlines()):
        ref = row["Reference"]
        if not ref.startswith("R") or row["Qty for four channels"] == "0":
            continue
        end = row["Location"]
        mapped = {
            "/LINE": end,
            "/MID": end + " midpoint",
            "/P2": "+24" if end == "Field" else "0",
            "/P3": "PNP" if end == "Field" else "AI",
        }
        pins = [mapped[pin_to_node[ref, i]] for i in ("1", "2")]
        resistors[end + "." + ref] = (*pins, float(row["Specification"].split()[0]))
    return resistors


def solve(resistors, light, cable=0.1, failure=None, supply=24):
    nodes = (
        "Field",
        "Cabinet",
        "AI",
        *sorted(
            {
                n
                for a, b, _ in resistors.values()
                for n in (a, b)
                if n.endswith(" midpoint")
            }
        ),
    )
    mat = np.zeros((len(nodes), len(nodes)))
    rhs = np.zeros(len(nodes))
    for name, (a, b, r) in {**resistors, "line": ("Field", "Cabinet", cable)}.items():
        if failure == (name, "open") or (not light and b == "PNP"):
            continue
        if failure == (name, "short"):
            r = 0.001
        for source, other in ((a, b), (b, a)):
            if source not in nodes:
                continue
            i = nodes.index(source)
            mat[i, i] += 1 / r
            if other in nodes:
                mat[i, nodes.index(other)] -= 1 / r
            elif other in ("+24", "PNP"):
                rhs[i] += supply / r
    ai = np.linalg.lstsq(mat, rhs, rcond=None)[0][2]
    return round(float(ai), 5), decode(
        min(ADC_MAX, max(0, round(ai * ADC_MAX / ADC_FS)))
    )


def study():
    resistors = network()
    faults = {}
    for name in resistors:
        for fault in ("open", "short"):
            faults[name + " " + fault] = {
                optical: solve(resistors, optical == "light", failure=(name, fault))
                for optical in ("light", "dark")
            }
    aliases = [
        r
        for r in range(0, 20001, 10)
        if solve(resistors, True, max(r, 0.1))[1] == "dark"
    ]
    # Both field sources at the upper rail, negligible cable resistance and an
    # unloaded ADC maximize input voltage for each surviving passive network.
    peak = (0, "")
    total = 0
    for ratios in product((0.98, 1.02), repeat=len(resistors)):
        parts = {
            name: (a, b, r * k)
            for (name, (a, b, r)), k in zip(resistors.items(), ratios)
        }
        for name in parts:
            for fault in ("open", "short"):
                raw, _ = solve(
                    parts, True, cable=0.001, failure=(name, fault), supply=26.4
                )
                peak = max(peak, (raw, name + " " + fault))
                total += 1
    return dict(
        nominal_input_v={
            s: solve(resistors, s == "light")[0] for s in ("light", "dark")
        },
        component_faults=faults,
        upper_rail_single_fault_corners=total,
        max_input_single_fault_v=peak[0],
        worst_single_fault=peak[1],
        resistive_line_false_dark_ohms=[min(aliases), max(aliases)],
        resistive_step_ohms=10,
    )


if __name__ == "__main__":
    result = study()
    (HERE / "results/line-component-faults.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )
    print(result)
