"""Refine root jacket envelopes and check the invariant end arcs against native clamp stock."""

import json
import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd_root_cable import CLAMP, DEST, LEADS, geometry, JACKET_MM
from joint_mount_chd_middle_cable import sections
from joint_mount_chd_swept_native import refine
from joint_mount_chd_swept_stock import stock
from kit import transform


def mouth_gaps(lead, clamp):
    g = geometry([0], lead)
    curves = sections(lead, g, np.array([0, 0.5, 1]))[0]
    gaps = []
    for pts, f in [
        (curves[0], transform(roll_z=lead.source_clock * 90)),
        (curves[-1], g["F"][0]),
    ]:
        edge = cq.Edge.makeThreePointArc(*(cq.Vector(*p) for p in pts))
        part = cq.Solid.sweep(
            cq.Wire.makeCircle(JACKET_MM / 2, edge.startPoint(), edge.tangentAt(0)),
            [],
            edge,
        )
        gaps.append(part.distance(clamp.moved(location(f))))
    return gaps


def run():
    solids = {group + "/" + name: part for group, name, part in stock()}
    clamp = cq.importers.importStep(str(CLAMP / "clamp.step")).val()
    report = []
    for lead in LEADS:
        rec = json.loads((DEST / f"lane-{lead.lane}-bounds.json").read_bytes())
        with np.load(DEST / f"lane-{lead.lane}-queries.npz") as z:
            exact = {key: refine(z[key], solids[key], spacing=0.5) for key in z.files}
        assert set(rec["queries"]) == set(exact)
        assert all("/clamp-" not in key for key in exact), (
            "Reclock native clamp queries before refinement"
        )
        arm = []
        fixtures = []
        for key, row in rec["closest"].items():
            gap = (
                min(exact[key]["lower_mm"], rec["threshold_mm"])
                if key in exact
                else row["mm"]
            )
            (fixtures if key.startswith("fixture/") else arm).append((gap, key))
        report.append(
            dict(
                lane=lead.lane,
                arm_mm=min(arm)[0],
                arm_part=min(arm)[1],
                fixture_mm=min(fixtures)[0],
                fixture_name=min(fixtures)[1],
                grip_mm=mouth_gaps(lead, clamp),
                downstream_mm=rec["downstream_independent_bounds_mm"],
                refinements=exact,
            )
        )
    (DEST / "native-clearance.json").write_text(json.dumps(report, indent=2) + "\n")
    assert all(
        min(r["arm_mm"], r["fixture_mm"], *r["grip_mm"], *r["downstream_mm"].values())
        > 0
        for r in report
    )


if __name__ == "__main__":
    run()
