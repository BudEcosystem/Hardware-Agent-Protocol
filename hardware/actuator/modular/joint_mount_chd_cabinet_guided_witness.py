"""Native refinement of fixed stock and circular-rod contact at the camera stand."""

import json

import cadquery as cq
import numpy as np

from joint_mount_chd_cabinet import JACKET_MM, LANES
from joint_mount_chd_cabinet_guide import DEST
from joint_mount_chd_cabinet_guide_cad import split_guide, wire
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_root_cable import BASE
from joint_mount_chd_swept_stock import stock
from kit import Layout


def relaxed_elements(points, y):
    """Reconstruct each constant-curvature element from its chord and entering tangent."""
    slope = -np.pi / 2
    for a, b in zip(points[:-1], points[1:]):
        chord = b - a
        direction = np.arctan2(chord[1], chord[0])
        half = np.arctan2(np.sin(direction - slope), np.cos(direction - slope))
        normal = np.array([-np.sin(direction), np.cos(direction)])
        mid = (a + b) / 2 - normal * np.linalg.norm(chord) / 2 * np.tan(half / 2)
        slope += 2 * half
        start, middle, end = [cq.Vector(-u, y, z) for u, z in (a, mid, b)]
        if abs(half) < 1e-6:
            yield cq.Edge.makeLine(start, end)
        else:
            yield cq.Edge.makeThreePointArc(start, middle, end)


def run():
    raw = json.loads((DEST / "guided-sweep.json").read_bytes())
    arm, _ = assemble(list(stock()), Layout.read(BASE / "layout.json"), [62, 36, 18, 0])
    solids = dict(arm)
    guides = list(split_guide().values())
    wires = [wire(y) for y in LANES]
    gaps = {key: [] for key in ("first_arc_mm", "free_mm", "guide_mm", "panel_mm")}
    refinements = []
    for row in raw["rigid"]:
        for key, values in gaps.items():
            gap = row[key]
            if gap <= 1e-7:
                assert row["group"] == "0-fixed" and key in ("first_arc_mm", "guide_mm")
                part = solids[row["name"]]
                targets = wires if key == "first_arc_mm" else guides
                gap = min(v.distance(part) for v in targets)
                volume = sum(
                    v.intersect(part).Volume()
                    for v in targets
                    if v.distance(part) < 1e-6
                )
                assert volume < 1e-6
                if gap < 1e-6:
                    assert key == "guide_mm" and row["name"] in (
                        "clamp-0-bridge",
                        "clamp-0-jacket-cap",
                    )
                refinements.append(
                    dict(name=row["name"], key=key, gap_mm=gap, overlap_mm3=volume)
                )
            values.append(gap)
    summary = dict(
        recorded_states=raw["samples"],
        moving_spans=raw["moving"],
        fixed_pairs=refinements,
        shape_cases=raw["shape_cases"],
        rigid_solids=len(raw["rigid"]),
        minimum_mm={k: min(v) for k, v in gaps.items()},
    )
    (DEST / "sweep-refined.json").write_text(json.dumps(summary, indent=2) + "\n")

    rec = json.loads((DEST / "near-limit/installation.json").read_bytes())
    hit = rec["elastic_preflight"]["wire_fixture_bounds"]["camera-stand"]
    y = LANES[hit["lane"] - 1]
    with np.load(DEST / "guided-curves.npz") as data:
        edges = list(relaxed_elements(data[hit["case"]] * 1000, y))
    # Only elements within one jacket radius of the mast footprint can intersect.
    relevant = [
        e
        for e in edges
        if e.BoundingBox().xmin < -199 + JACKET_MM / 2
        and e.BoundingBox().xmax > -211 - JACKET_MM / 2
    ]
    tubes = []
    for e in relevant:
        profile = cq.Wire.makeCircle(JACKET_MM / 2, e.startPoint(), e.tangentAt(0))
        tubes.append(cq.Solid.sweep(profile, [], cq.Wire.assembleEdges([e])))
    nominal = wires[hit["lane"] - 1]
    rows = []
    for height in (35, 41):
        mast = cq.Solid.makeBox(12, 12, height, cq.Vector(-211, -1, 0))
        rows.append(
            dict(
                height_mm=height,
                native_nominal_mm=nominal.distance(mast),
                nearby_relaxed_gap_mm=min(t.distance(mast) for t in tubes),
                overlap_mm3=sum(t.intersect(mast).Volume() for t in tubes),
            )
        )
    assert rows[0]["overlap_mm3"] < 1e-7 and rows[0]["nearby_relaxed_gap_mm"] > 0
    assert rows[1]["native_nominal_mm"] > 0 and rows[1]["overlap_mm3"] > 0
    cq.exporters.export(
        cq.Compound.makeCompound([mast, *tubes]), str(DEST / "stand-contact.step")
    )
    report = dict(
        preflight=hit,
        rows=rows,
        reconstructed_elements=len(edges),
        nearby_elements=len(tubes),
    )
    (DEST / "elastic-witness.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
