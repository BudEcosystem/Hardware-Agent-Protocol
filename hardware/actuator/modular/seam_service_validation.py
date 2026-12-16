"""Evaluate the index matrix, the original screw and a restrictive installed guard."""

import argparse
import json
from pathlib import Path

import cadquery as cq

from cad import disc, ring
from kit import Layout
from seam_service_cad import BOLT_R, direction, inspect, load_parts, overlap


def mating_matrix(parent):
    parts = load_parts()
    rows = []
    for child in ("joint", "link", "elbow"):
        for clock in range(4):
            # Passive pairs need a powered base to be legal arm arrangements.
            modules = [(parent, 0), (child, clock)]
            if parent != "joint" and child != "joint":
                modules.insert(0, ("joint", 0))
            layout = Layout(modules, 0.25, 70)
            trial = inspect(layout, parts)
            rows.append(
                dict(
                    parent=parent,
                    child=child,
                    clock=clock,
                    modules=modules,
                    assembly=layout.identity,
                    stations=trial["stations"][-4:],
                )
            )
    return rows


def controls(out):
    parts = load_parts()
    results = {}
    for kind, solid in parts.items():
        cases = []
        for k in range(4):
            center = BOLT_R * direction(45 + 90 * k)
            stock = disc(5, 30.5, 6, center)
            low = disc(6.8, 30.5, 3.3, center)
            cases.append(
                dict(
                    station=k + 1,
                    cap_overlap_mm3=overlap(solid, stock),
                    collar_overlap_mm3=overlap(solid, low),
                    collar_gap_mm=solid.distance(low),
                )
            )
        results[kind] = cases
    assert all(
        r["cap_overlap_mm3"] > 150 and abs(r["collar_gap_mm"] - 0.7) < 1e-5
        for r in results["joint"]
    )
    layout = Layout([("joint", 0), ("joint", 1)], 0.25, 70)
    (out / "guard-layout.json").write_text(
        json.dumps(layout.to_spec(), indent=2) + "\n"
    )
    path = out / "guard.step"
    cq.exporters.export(ring(53, 16, 193, 1.5), str(path))
    guard = cq.importers.importStep(str(path)).val()
    with_guard = inspect(layout, parts, fixtures=[("Guard", guard)])
    no_guard = inspect(layout, parts)
    assert no_guard["passed"] and not with_guard["passed"]
    assert all(r["entry_deg"] is None for r in with_guard["stations"])
    return dict(control_heads=results, without_guard=no_guard, with_guard=with_guard)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("study", choices=("joint", "link", "elbow", "controls"))
    a = parser.parse_args()
    result = controls(a.out) if a.study == "controls" else mating_matrix(a.study)
    (a.out / (a.study + ".json")).write_text(json.dumps(result, indent=2) + "\n")
