"""Enclose the three new leads against installed hardware, fixtures and downstream spans."""

from collections import defaultdict
import json
import numpy as np

from joint_mount_chd_middle_cable import (
    LEADS as MIDDLE,
    geometry as middle_geometry,
    sections,
)
from joint_mount_chd_middle_clearance import installed_bounds, section_slice
from joint_mount_chd_root_cable import (
    BASE,
    CLAMP,
    DEST,
    OUT,
    JACKET_MM,
    LEADS,
    geometry,
)
from joint_mount_chd_swept_cable import (
    box_distance,
    chain,
    envelopes,
    fixture_bound,
    local_boxes,
)
from kit import Layout

SLICES = 20
BLOCK = 32


def samples(angles, lead, solve):
    g = solve(angles, lead)
    points = np.empty((len(angles), 4 * SLICES, 3))
    for start in range(0, len(angles), 512):
        sl = slice(start, start + 512)
        points[sl] = sections(
            lead, section_slice(g, sl), (np.arange(SLICES) + 0.5) / SLICES
        ).reshape(-1, 4 * SLICES, 3)
    return points, g["lengths"] / (2 * SLICES) + JACKET_MM / 2


def cover_in_frame(points, rad, frames, inverse=False):
    lo = np.full(points.shape[1:], np.inf)
    hi = -lo
    for i in range(0, len(points), 512):
        f = frames[i : i + 512]
        p = points[i : i + 512]
        if inverse:
            p = (p - f[:, None, :3, 3]) @ f[:, :3, :3]
        else:
            p = p @ f[:, :3, :3].transpose(0, 2, 1) + f[:, None, :3, 3]
        lo = np.minimum(lo, p.min(0))
        hi = np.maximum(hi, p.max(0))
    return lo, hi, np.repeat(rad.max(0), SLICES)


def downstream(q, layout):
    u = np.unique(q[:, 1])
    covers = {}
    for lead in MIDDLE:
        p, r = samples(u, lead, middle_geometry)
        covers[f"J2-J3 branch {lead.lane}"] = (
            p.min(0),
            p.max(0),
            np.repeat(r.max(0), SLICES),
        )
    angles, ix = np.unique(q[:, 2], return_inverse=True)
    p, r = envelopes(angles, SLICES)
    lo = np.full(p.shape[1:], np.inf)
    hi = -lo
    for i in range(0, len(q), 1024):
        sl = slice(i, i + 1024)
        f = chain(layout, q[sl])
        rel = np.linalg.inv(f["4-fixed"]) @ f["8-fixed"]
        pts = p[ix[sl]] @ rel[:, :3, :3].transpose(0, 2, 1) + rel[:, None, :3, 3]
        lo = np.minimum(lo, pts.min(0))
        hi = np.maximum(hi, pts.max(0))
    covers["J3-J4 branch 4"] = lo, hi, np.repeat(r.max(0), SLICES)
    return covers


def run():
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    angles, ix = np.unique(q[:, 0], return_inverse=True)
    layout = Layout.read(BASE / "layout.json")
    fr = chain(layout, np.column_stack([angles, np.zeros((len(angles), 3))]))
    target = np.linalg.inv(fr["0-fixed"]) @ fr["4-fixed"]
    parts = installed_bounds()
    for group, entries in parts.items():
        for i, (name, lo, hi) in enumerate(entries):
            if name.startswith("clamp-0-"):
                entries[i] = (
                    name,
                    np.array([-hi[1], lo[0], lo[2]]),
                    np.array([-lo[1], hi[0], hi[2]]),
                )
    downstream_boxes = downstream(q, layout)
    fixtures = json.loads((OUT / "motion/fixture-envelopes.json").read_bytes())
    segments = json.loads((CLAMP / "bench-motion/records.json").read_bytes())[
        "segments"
    ]
    times = []
    for s in segments:
        ticks = np.arange(s["offset"], s["offset"] + s["samples"])
        times.extend(
            np.pad(ticks, (0, (-len(ticks)) % BLOCK), mode="edge").reshape(-1, BLOCK)
        )
    times = np.asarray(times)
    for lead in LEADS:
        pts, rad = samples(angles, lead, geometry)
        lo, hi, r = cover_in_frame(pts, rad, target, inverse=True)
        leads = {}
        for name, (a, b, s) in downstream_boxes.items():
            leads[name] = float(
                (box_distance(lo[:, None], hi[:, None], a, b) - r[:, None] - s).min()
            )
        closest = {}
        narrow = defaultdict(list)

        def register(name, gaps, ticks):
            i, j = np.unravel_index(gaps.argmin(), gaps.shape)
            val = float(gaps[i, j])
            if name not in closest or val < closest[name]["mm"]:
                closest[name] = dict(mm=val, tick=int(ticks[i, 0]), slice=int(j))

        for start in range(0, len(times), 48):
            t = times[start : start + 48]
            ids = t.ravel()
            frames = chain(layout, q[ids])
            source = frames["0-fixed"]
            cloud, radius = pts[ix[ids]], rad[ix[ids]]
            lo, hi, r = local_boxes(cloud, radius, source, source, BLOCK)
            register("fixture/table", lo[:, :, 2] - r, t)
            for obj in fixtures:
                register("fixture/" + obj["name"], fixture_bound(lo, hi, r, obj), t)
            for group, entries in parts.items():
                lo, hi, r = local_boxes(cloud, radius, source, frames[group], BLOCK)
                outer = (
                    box_distance(
                        lo,
                        hi,
                        np.min([e[1] for e in entries], axis=0),
                        np.max([e[2] for e in entries], axis=0),
                    )
                    - r
                )
                active = outer.min(1) < 20
                if np.any(~active):
                    register(group + "/group box", outer[~active], t[~active])
                if not np.any(active):
                    continue
                low, high, bound, ticks = lo[active], hi[active], r[active], t[active]
                for name, a, b in entries:
                    key = group + "/" + name
                    gaps = box_distance(low, high, a, b) - bound
                    if name.startswith("clamp-0-"):
                        gaps[:, :SLICES] = np.inf
                    if name.startswith("clamp-4-"):
                        gaps[:, -SLICES:] = np.inf
                    register(key, gaps, ticks)
                    row, col = np.where(gaps < 2.0)
                    if len(row):
                        narrow[key].append(
                            np.column_stack(
                                [
                                    ticks[row, 0],
                                    ticks[row, -1],
                                    col,
                                    low[row, col],
                                    high[row, col],
                                    bound[row, col],
                                ]
                            )
                        )
        np.savez_compressed(
            DEST / f"lane-{lead.lane}-queries.npz",
            **{key: np.concatenate(rows) for key, rows in narrow.items()},
        )
        report = dict(
            states=len(q),
            body_solids=sum(map(len, parts.values())),
            fixture_count=len(fixtures),
            threshold_mm=2.0,
            downstream_independent_bounds_mm=leads,
            closest=closest,
            queries={k: sum(map(len, v)) for k, v in narrow.items()},
        )
        (DEST / f"lane-{lead.lane}-bounds.json").write_text(
            json.dumps(report, indent=2) + "\n"
        )
        print(lead.lane, leads, report["queries"], flush=True)


if __name__ == "__main__":
    run()
