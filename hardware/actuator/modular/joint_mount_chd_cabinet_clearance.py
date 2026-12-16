"""Enclose installed cabinet leads against all recorded arm states and rotating cable sections."""

import json
import numpy as np
from joint_mount_chd_cabinet import DEST, LANES, cover, route, FACE, ENTRY_Z, JACKET_MM
from joint_mount_chd_middle_clearance import installed_bounds
from joint_mount_chd_middle_cable import LEADS as MIDDLE, geometry as middle_geometry
from joint_mount_chd_root_cable import BASE, CLAMP, LEADS, geometry
from joint_mount_chd_root_clearance import samples
from joint_mount_chd_root_fixture import segment_box_distance
from joint_mount_chd_swept_cable import chain, envelopes, box_distance
from kit import Layout

# Encloses the complete panel coupon, screw heads and feedthrough including the cap.
PANEL_LOW = np.array([FACE - 7, -54.0, ENTRY_Z - 45])
PANEL_HIGH = np.array([FACE + 18, 54.0, ENTRY_Z + 45])


def distances(box_lo, box_hi, wires):
    center = (box_lo + box_hi) / 2
    half = (box_hi - box_lo) / 2
    return [
        float((segment_box_distance(a - center, b - center, half) - r).min())
        for a, b, r in wires
    ]


def envelope(points, radius, ix, q, group, layout):
    n = points.shape[1]
    lo = np.full((n, 3), np.inf)
    hi = -lo
    for i in range(0, len(q), 1024):
        sl = slice(i, i + 1024)
        f = chain(layout, q[sl])[group]
        p = points[ix[sl]] @ f[:, :3, :3].transpose(0, 2, 1) + f[:, None, :3, 3]
        lo = np.minimum(lo, p.min(0))
        hi = np.maximum(hi, p.max(0))
    return lo, hi, np.repeat(radius.max(0), n // 4)


def plane_gap(up, z0):
    minima = []
    for lane in LANES:
        values = []
        for edge in route(lane):
            loc = [0.0, 1.0]
            if edge.radius:
                # A stationary normal projection satisfies t.n cos(a) + s.n sin(a) = 0.
                theta = np.arctan2(-edge.tangent @ up, edge.normal @ up)
                for turn in range(-1, 3):
                    f = (theta + turn * np.pi) * edge.radius / edge.length
                    if 0 < f < 1:
                        loc.append(f)
            values.extend((edge.at(loc) - [0, 0, z0]) @ up - JACKET_MM / 2)
        minima.append(min(values))
    return float(min(minima))


def run():
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    layout = Layout.read(BASE / "layout.json")
    wires = [cover(y) for y in LANES]
    solids = installed_bounds()
    groups = {}
    for group, items in solids.items():
        boxes = []
        for name, lo, hi in items:
            if name.startswith("clamp-0-"):
                lo, hi = (
                    np.array([-hi[1], lo[0], lo[2]]),
                    np.array([-lo[1], hi[0], hi[2]]),
                )
            boxes.append((lo, hi))
        lo, hi = np.asarray(boxes).transpose(1, 0, 2)
        groups[group] = (
            (lo + hi) / 2,
            (hi - lo) / 2,
            np.full_like(lo, np.inf),
            np.full_like(hi, -np.inf),
        )
    for i in range(0, len(q), 1024):
        frames = chain(layout, q[i : i + 1024])
        for group, (c, h, low, high) in groups.items():
            f = frames[group]
            rot = f[:, :3, :3].transpose(0, 2, 1)
            mid = c @ rot + f[:, None, :3, 3]
            extent = h @ abs(rot)
            np.minimum(low, (mid - extent).min(0), out=low)
            np.maximum(high, (mid + extent).max(0), out=high)
    rows = []
    for group, (_, _, lo, hi) in groups.items():
        for (name, *_), a, b in zip(solids[group], lo, hi):
            rows.append(
                dict(
                    name=name,
                    group=group,
                    feeds_mm=distances(a, b, wires),
                    panel_mm=float(box_distance(a, b, PANEL_LOW, PANEL_HIGH)),
                )
            )
    moving = {}
    for j, leads, solve in [
        (0, LEADS, geometry),
        (1, MIDDLE, middle_geometry),
        (2, [None], None),
    ]:
        angles, ix = np.unique(q[:, j], return_inverse=True)
        for lead in leads:
            p, r = samples(angles, lead, solve) if lead else envelopes(angles, 20)
            lo, hi, r = envelope(p, r, ix, q, f"{(0, 4, 8)[j]}-fixed", layout)
            gaps = np.min(
                [np.array(distances(a, b, wires)) - s for a, b, s in zip(lo, hi, r)],
                axis=0,
            )
            panel = float((box_distance(lo, hi, PANEL_LOW, PANEL_HIGH) - r).min())
            moving[f"J{j + 1}-J{j + 2} channel {lead.lane if lead else 4}"] = dict(
                feeds_mm=gaps.tolist(), panel_mm=panel
            )
    from joint_mount_chd_harness_loads import FIELD

    up = -np.asarray(FIELD) / np.linalg.norm(FIELD)
    level = plane_gap(np.array([0, 0, 1.0]), 0.0)
    # Orient the local plane toward the lowest bend in the adverse azimuth sweep.
    tilts = np.deg2rad(np.arange(360))
    a = np.deg2rad(2.0)
    ups = np.c_[
        np.sin(a) * np.cos(tilts),
        np.sin(a) * np.sin(tilts),
        np.full(len(tilts), np.cos(a)),
    ]
    worst = min(plane_gap(u, 0.0) for u in ups)
    # Between the 1-degree witnesses, bound normal rotation times the largest point radius.
    pad = 350 * np.sin(a) * np.deg2rad(0.5)
    result = dict(
        states=len(q),
        arm_solids=len(rows),
        rigid=rows,
        moving=moving,
        table_mm=dict(
            enrolled_plane=level,
            level_bench_through_root_origin=plane_gap(up, 0),
            adverse_2deg_through_root_origin=worst,
            all_azimuth_lower_at_support_z_minus22=worst + 22 * np.cos(a) - pad,
        ),
    )
    (DEST / "sweep.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        "queries",
        [
            (x["group"], x["name"], round(min(x["feeds_mm"]), 2))
            for x in rows
            if min(x["feeds_mm"]) < 3
        ],
        flush=True,
    )
    print("moving", moving, "plane", result["table_mm"], flush=True)


if __name__ == "__main__":
    run()
