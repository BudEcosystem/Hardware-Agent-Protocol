"""Reopen the seated six-axis workcell, fit the clamps and check 15 moving DC spans."""

from hashlib import sha256
from itertools import combinations
import csv
import json

import cadquery as cq
from OCP.GCPnts import GCPnts_AbscissaPoint
import numpy as np

from cad import location
from joint_mount_chd_installed_fasteners import ARM, parts, intersects, nearby
from joint_mount_chd25_power_spans import (
    BEND,
    DEST,
    LAYOUT,
    MISSION,
    OD,
    RADIUS,
    Z,
    control_directions,
    geometry,
    solve,
)
from kit import transform
from joint_mount_chd25_power_spans import curves
from scipy.spatial import cKDTree


def local_wire(g, h):
    a, b, n, m, end_z, bend, c, d = g
    b, m, end_z, d = b[0], m[0], end_z[0], d[0]
    u, v = control_directions(g)
    mid = RADIUS * np.sin(bend / 2)
    outward = RADIUS * (1 - np.cos(bend / 2))

    def vector(p):
        return cq.Vector(*p)

    return cq.Wire.assembleEdges(
        [
            cq.Edge.makeThreePointArc(
                vector(a), vector(a + mid * Z + outward * n), vector(c)
            ),
            cq.Edge.makeBezier([vector(p) for p in (c, c + h * u, d + h * v[0], d)]),
            cq.Edge.makeThreePointArc(
                vector(d), vector(b - mid * end_z + outward * m), vector(b)
            ),
        ]
    )


def box_lower(a, b):
    return np.linalg.norm(
        [
            max(
                0,
                getattr(a, k + "min") - getattr(b, k + "max"),
                getattr(b, k + "min") - getattr(a, k + "max"),
            )
            for k in "xyz"
        ]
    )


def main():
    info = json.loads((DEST / "length-study.json").read_bytes())
    assert np.isclose(info["exit_angle_deg"], np.degrees(BEND))
    clocks = info["clocks_quarters"]
    q = json.loads((MISSION / "seated-focus-placement.json").read_bytes())["joint_deg"]
    frames = LAYOUT.frames(q)[0][::2]
    scene = parts(MISSION / "six-axis-seated-focus.step")
    assert len(scene) == 370
    solids = {n: s for n, (s, _) in scene.items()}
    base_clamp = {
        n: s
        for n, (s, _) in parts(ARM / "installed-clamp.step").items()
        if not n.startswith("jacket-") or n == "jacket-cap"
    }
    assert len(base_clamp) == 12
    # Confirm the selected material actually fits the CHD-25 housing and posts.
    added = {}
    for axis, (clock, frame) in enumerate(zip(clocks, frames, strict=True), 1):
        for offset in (0, 2) if axis <= 2 else (0,):
            mat = location(frame @ transform(roll_z=90 * (clock + offset)))
            for n, s in base_clamp.items():
                added[f"J{axis}-bank{offset}-{n}"] = s.moved(mat)
    boxes = {n: s.BoundingBox() for n, s in solids.items()}
    clamp_hits = []
    for n, s in added.items():
        bb = s.BoundingBox()
        for k, x in solids.items():
            if nearby(bb, boxes[k]):
                volume = intersects(s, x)
                if volume > 1e-5:
                    clamp_hits.append([n, k, volume])
        solids[n] = s
        boxes[n] = bb
    paths = {}
    sampled = {}
    lengths = {}
    for row in csv.DictReader((DEST / "span-schedule.csv").open()):
        i, branch = int(row["span"]), int(row["branch"])
        length = float(row["free_length_mm"])
        g = geometry(
            i,
            clocks[i - 1],
            clocks[i],
            branch,
            [q[i - 1]],
            float(row.get("exit_deg", 90)),
            (float(row.get("source_yaw_deg", 0)), float(row.get("target_yaw_deg", 0))),
        )
        handles = solve(g, length)
        local = local_wire(g, handles[0])
        wire = local.moved(location(frames[i - 1]))
        name = f"P{branch}-J{i}-J{i + 1}"
        measured = sum(
            GCPnts_AbscissaPoint.Length_s(e._geomAdaptor(), 1e-8) for e in wire.Edges()
        )
        lengths[name] = [measured, length]
        assert abs(measured - length) < 0.001
        paths[name] = wire
        sampled[name] = (
            curves(g, handles, np.linspace(0, 1, 241))[0] @ frames[i - 1][:3, :3].T
            + frames[i - 1][:3, 3]
        )
    wires = {n: s.BoundingBox() for n, s in paths.items()}
    near_wires = []
    for (n, s), (k, other) in combinations(paths.items(), 2):
        if box_lower(wires[n], wires[k]) < OD + 5:
            rough = cKDTree(sampled[n]).query(sampled[k])[0].min()
            if rough > OD + 12:
                continue
            gap = s.distance(other) - OD
            if gap < 5:
                near_wires.append([n, k, gap])
    # A jacket centerline strictly inside another solid is a positive-volume
    # interference witness. A clear list alone cannot certify free space.
    obstacle_hits = []
    for n, xyz in sampled.items():
        for k, obj in solids.items():
            bb = boxes[k]
            low = np.array([bb.xmin, bb.ymin, bb.zmin])
            high = np.array([bb.xmax, bb.ymax, bb.zmax])
            candidates = xyz[np.all((xyz > low + 1e-5) & (xyz < high - 1e-5), axis=1)]
            for point in candidates:
                if obj.isInside(tuple(point), 1e-7):
                    obstacle_hits.append([n, k, point.tolist()])
                    break
    assembly = cq.Assembly(name="CHD25 six-axis DC harness fit study")
    for n, s in solids.items():
        color = scene[n][1] if n in scene else cq.Color("gray")
        assembly.add(s, name=n, color=color)
    for n, wire in paths.items():
        tube = cq.Solid.sweep(
            cq.Wire.makeCircle(OD / 2, wire.startPoint(), wire.tangentAt(0)), [], wire
        )
        assert len(tube.Solids()) == 1 and tube.isValid()
        assert (
            abs(tube.Volume(tol=1e-7) / (np.pi * (OD / 2) ** 2 * lengths[n][1]) - 1)
            < 0.001
        )
        assembly.add(tube, name=n, color=cq.Color("darkorange"))
    step = DEST / "six-axis-power-dress-fit.step"
    assembly.export(str(step))
    opened = parts(step)
    assert set(opened) == set(solids) | set(paths)
    assert sum(len(s.Solids()) for s, _ in opened.values()) == 481
    report = dict(
        reference_pose_deg=q,
        original_solids=len(scene),
        clamp_solids=len(added),
        free_spans=len(paths),
        reopened_solids=len(opened),
        clamp_interference=clamp_hits,
        cable_center_inside_hardware=obstacle_hits,
        clamps_clock_quarters=clocks,
        cable_pairs_under_5mm=sorted(near_wires, key=lambda x: x[-1]),
        lengths_mm=lengths,
        step_sha256=sha256(step.read_bytes()).hexdigest(),
    )
    (DEST / "seated-cad-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        "clamp, cable/solid, cable/cable hits:",
        len(clamp_hits),
        len(obstacle_hits),
        sum(g < 0 for _, _, g in near_wires),
        flush=True,
    )


def verify_park_witness():
    witness = json.loads((DEST / "segment-review.json").read_bytes())["worst"]
    mission = json.loads((MISSION / witness["case"] / "mission.json").read_bytes())
    move = next(m for m in mission["moves"] if m["id"] == witness["operation"])
    q = move["settled_deg"]
    frames = LAYOUT.frames(q)[0][::2]
    jackets = []
    wires = []
    for row in csv.DictReader((DEST / "span-schedule.csv").open()):
        i = int(row["span"])
        branch = int(row["branch"])
        if f"P{branch} J{i}-J{i + 1}" not in witness["pair"]:
            continue
        g = geometry(
            i,
            int(row["source_clock"]),
            int(row["target_clock"]),
            branch,
            [q[i - 1]],
            float(row.get("exit_deg", 90)),
            (float(row.get("source_yaw_deg", 0)), float(row.get("target_yaw_deg", 0))),
        )
        w = local_wire(g, solve(g, float(row["free_length_mm"]))[0]).moved(
            location(frames[i - 1])
        )
        wires.append(w)
        jackets.append(
            cq.Solid.sweep(
                cq.Wire.makeCircle(OD / 2, w.startPoint(), w.tangentAt(0)), [], w
            )
        )
    assert len(jackets) == 2
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    nearest = BRepExtrema_DistShapeShape(wires[0].wrapped, wires[1].wrapped)
    assert nearest.IsDone()
    gap = nearest.Value() - OD
    assert (
        witness["min_gap_lower_mm"] - 1e-5 <= gap <= witness["min_gap_upper_mm"] + 1e-5
    )
    # Prove actual common material by an interior ball in both native jacket
    # solids. Surface booleans can miss nearly coplanar sweep seams at park.
    ball = 0.0
    for i in range(1, nearest.NbSolution() + 1):
        a = nearest.PointOnShape1(i)
        b = nearest.PointOnShape2(i)
        center = (np.array(a.Coord()) + b.Coord()) / 2
        if all(j.isInside(tuple(center), 1e-7) for j in jackets):
            point = cq.Vertex.makeVertex(*center)
            ball = max(
                0,
                min(
                    cq.Compound.makeCompound(j.Faces()).distance(point) for j in jackets
                )
                - 1e-4,
            )
            if ball > 0.1:
                break
    assert ball > 0.1, (gap, ball)
    volume = 4 * np.pi * ball**3 / 3
    out = dict(
        **witness,
        settled_deg=q,
        native_centerline_gap_minus_od_mm=gap,
        interior_point_mm=center.tolist(),
        common_ball_radius_mm=ball,
        swept_jacket_intersection_lower_mm3=volume,
    )
    (DEST / "park-interference.json").write_text(json.dumps(out, indent=2) + "\n")
    print(witness["pair"], gap, volume, flush=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--park-witness", action="store_true")
    if parser.parse_args().park_witness:
        verify_park_witness()
    else:
        main()
