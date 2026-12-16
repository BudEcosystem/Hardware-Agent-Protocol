"""Reopen and check the two upstream jackets alongside the routed wrist cable."""

import json
import math
import cadquery as cq
import numpy as np

from cad import location
from joint_mount_chd_distal_cad import cable as wrist_cable
from joint_mount_chd_distal_cable import distal_frame
from joint_mount_chd_middle_cable import (
    BASE,
    DEST,
    JACKET_MM,
    LEADS,
    geometry,
    sections,
)
from joint_mount_chd_swept_stock import stock
from kit import Layout, transform


def jacket(lead, angle, solve=geometry):
    g = solve(np.array([angle]), lead)
    rows = sections(lead, g, np.array([0.0, 0.5, 1.0]))[0]
    np.testing.assert_allclose(rows[:-1, -1], rows[1:, 0], atol=1e-8)
    edges = [cq.Edge.makeThreePointArc(*(cq.Vector(*v) for v in row)) for row in rows]
    path = cq.Wire.assembleEdges(edges)
    tube = cq.Solid.sweep(
        cq.Wire.makeCircle(JACKET_MM / 2, edges[0].startPoint(), edges[0].tangentAt(0)),
        [],
        path,
    )
    assert tube.isValid() and np.isclose(path.Length(), lead.length, rtol=1e-10)
    assert np.isclose(
        tube.Volume(), math.pi * (JACKET_MM / 2) ** 2 * lead.length, rtol=1e-7
    )
    return tube


def body_at(layout, pose, solids):
    frames, tcp = layout.frames(pose)
    for group, name, solid in solids:
        i, kind = group.split("-")
        i = int(i)
        f = (frames + [tcp])[i]
        if kind == "output":
            j = sum(k == "joint" for k, _ in layout.modules[:i])
            f = f @ transform(roll_z=pose[j])
        if name.startswith("clamp-4-"):
            f = f @ transform(roll_z=90 * LEADS[0].source_clock)
        yield name, solid.moved(location(f))


def box(s):
    b = s.BoundingBox()
    return np.array([b.xmin, b.ymin, b.zmin]), np.array([b.xmax, b.ymax, b.zmax])


def nearest(jacket, obstacles):
    lo, hi = box(jacket)
    bounds = []
    for name, part in obstacles:
        obstacle_lo, h = box(part)
        bounds.append(
            (
                np.linalg.norm(np.maximum(np.maximum(obstacle_lo - hi, lo - h), 0)),
                name,
                part,
            )
        )
    best = np.inf
    hits = []
    nearest_name = None
    for lower, name, part in sorted(bounds, key=lambda r: r[0]):
        if lower > best + 1e-6:
            break
        distance = jacket.distance(part)
        if distance < best:
            best = distance
            nearest_name = name
        if distance < 1e-6:
            hits.append((name, jacket.intersect(part).Volume()))
    return dict(nearest=nearest_name, gap_mm=best, intersections=hits)


def run():
    layout = Layout.read(BASE / "layout.json")
    solids = list(stock())
    report = []
    for pose in ([0, 0, 0, 0], [62, 36, 18, 0], [55.0, 49.88576, 24.94325, 0]):
        frames, _ = layout.frames(pose)
        arm = list(body_at(layout, pose, solids))
        middle = [
            jacket(lead, np.deg2rad(pose[1])).moved(location(frames[4]))
            for lead in LEADS
        ]
        wrist = wrist_cable(distal_frame(), np.deg2rad(pose[2])).moved(
            location(frames[8])
        )
        row = dict(
            pose_deg=pose,
            leads=[nearest(j, arm) for j in middle],
            interlead_gap_mm=middle[0].distance(middle[1]),
            interlead_overlap_mm3=middle[0].intersect(middle[1]).Volume(),
            wrist_gaps_mm=[j.distance(wrist) for j in middle],
        )
        print(row, flush=True)
        report.append(row)
    (DEST / "native-poses.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
