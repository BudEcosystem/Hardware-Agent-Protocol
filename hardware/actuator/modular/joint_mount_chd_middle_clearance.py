"""Check both middle spans against installed hardware, fixtures and the distal power lead."""

from collections import defaultdict
import json
import numpy as np

from joint_mount_chd_middle_cable import (
    BASE,
    CLAMP,
    OUT,
    DEST,
    LEADS,
    geometry,
    sections,
    JACKET_MM,
)
from joint_mount_chd_swept_cable import (
    box_distance,
    chain,
    envelopes,
    fixture_bound,
    local_boxes,
)
from kit import Layout

SLICES = 28
BLOCK = 32
REFINE = 3.0


def section_slice(geometry, sl):
    subset = {}
    for key, value in geometry.items():
        if key in ("a", "b"):
            subset[key] = tuple(x[sl] for x in value)
        elif key in ("B", "v", "F", "lengths", "k"):
            subset[key] = value[sl]
        else:
            subset[key] = value
    return subset


def installed_bounds():
    rows = json.loads((OUT / "motion/body-bounds.json").read_bytes())
    parts = defaultdict(list)
    for o in rows:
        lo, hi = np.array(o["low"]), np.array(o["high"])
        if o["name"].startswith("clamp-4-"):
            # J2 clock 270 about Z. Exact AABB transform for this quarter turn.
            assert all(lead.source_clock == 3 for lead in LEADS)
            lo, hi = np.array([lo[1], -hi[0], lo[2]]), np.array([hi[1], -lo[0], hi[2]])
        parts[o["group"]].append((o["name"], lo, hi))
    return parts


def across_wrist(pts, rad, angles, q3):
    # Express both interval covers in the fixed J3 frame; independent extrema
    # cover any pairing of the measured J2 and J3 angles, including unseen pairings.
    from joint_mount_chd_middle_cable import relative_frame
    from joint_mount_chd_swept_cable import rz

    F = rz(angles) @ relative_frame()
    inf = np.full(pts.shape[1:], np.inf)
    lo, hi = inf.copy(), -inf
    for i in range(0, len(F), 1024):
        sl = slice(i, i + 1024)
        p = (pts[sl] - F[sl, None, :3, 3]) @ F[sl, :3, :3]
        lo = np.minimum(lo, p.min(0))
        hi = np.maximum(hi, p.max(0))
    wrist, r = envelopes(np.unique(q3), 24)
    other = box_distance(lo[:, None], hi[:, None], wrist.min(0), wrist.max(0))
    gap = other - np.repeat(rad.max(0), SLICES)[:, None] - np.repeat(r.max(0), 24)
    return float(gap.min())


def run(lead):
    trace = CLAMP / "bench-motion"
    q = np.load(trace / "traces.npz")["q"]
    rec = json.loads((trace / "records.json").read_bytes())["segments"]
    u, ix = np.unique(q[:, 1], return_inverse=True)
    g = geometry(u, lead)
    # Generate in chunks to limit transient point-array size.
    pts = np.empty((len(u), 4 * SLICES, 3))
    for start in range(0, len(u), 1024):
        sl = slice(start, start + 1024)
        pts[sl] = sections(
            lead, section_slice(g, sl), (np.arange(SLICES) + 0.5) / SLICES
        ).reshape(-1, 4 * SLICES, 3)
    rad = g["lengths"] / (2 * SLICES) + JACKET_MM / 2
    wrist = across_wrist(pts, rad, u, q[:, 2])
    layout = Layout.read(BASE / "layout.json")
    parts = installed_bounds()
    fixtures = json.loads((OUT / "motion/fixture-envelopes.json").read_bytes())
    blocks = []
    for s in rec:
        t = np.arange(s["offset"], s["offset"] + s["samples"])
        blocks.extend(np.pad(t, (0, (-len(t)) % BLOCK), mode="edge").reshape(-1, BLOCK))
    blocks = np.array(blocks)
    nearest = {}
    narrow = defaultdict(list)

    def register(name, gap, t):
        i, j = np.unravel_index(gap.argmin(), gap.shape)
        v = float(gap[i, j])
        if name not in nearest or v < nearest[name]["bound_mm"]:
            nearest[name] = dict(
                bound_mm=v,
                first_tick=int(t[i, 0]),
                last_tick=int(t[i, -1]),
                slice=int(j),
            )

    for i in range(0, len(blocks), 64):
        t = blocks[i : i + 64]
        ids = t.ravel()
        f = chain(layout, q[ids])
        source = f["4-fixed"]
        cloud = pts[ix[ids]]
        radius = rad[ix[ids]]
        lo, hi, r = local_boxes(
            cloud, radius, source, np.broadcast_to(np.eye(4), source.shape), BLOCK
        )
        register("fixture/table", lo[:, :, 2] - r, t)
        for o in fixtures:
            register("fixture/" + o["name"], fixture_bound(lo, hi, r, o), t)
        for group, obs in parts.items():
            lo, hi, r = local_boxes(cloud, radius, source, f[group], BLOCK)
            outer = (
                box_distance(
                    lo,
                    hi,
                    np.min([a for _, a, _ in obs], axis=0),
                    np.max([b for _, _, b in obs], axis=0),
                )
                - r
            )
            active = outer.min(1) < 25
            if np.any(~active):
                register(group + "/enclosing-box", outer[~active], t[~active])
            if not np.any(active):
                continue
            l, h, b, tt = lo[active], hi[active], r[active], t[active]
            for name, p0, p1 in obs:
                key = group + "/" + name
                gap = box_distance(l, h, p0, p1) - b
                if name.startswith("clamp-4-"):
                    gap[:, :SLICES] = np.inf
                if name.startswith("clamp-8-"):
                    gap[:, -SLICES:] = np.inf
                register(key, gap, tt)
                row, col = np.where(gap < REFINE)
                if len(row):
                    narrow[key].append(
                        np.column_stack(
                            [
                                tt[row, 0],
                                tt[row, -1],
                                col,
                                l[row, col],
                                h[row, col],
                                b[row, col],
                            ]
                        )
                    )
    np.savez_compressed(
        DEST / f"lane-{lead.lane}-queries.npz",
        **{k: np.concatenate(v) for k, v in narrow.items()},
    )
    summary = dict(
        samples=len(q),
        body_solids=sum(map(len, parts.values())),
        wrist_bound_mm=wrist,
        threshold_mm=REFINE,
        closest=nearest,
        queries={k: sum(map(len, v)) for k, v in narrow.items()},
    )
    (DEST / f"lane-{lead.lane}-bounds.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )
    print(lead.lane, wrist, summary["queries"], flush=True)


if __name__ == "__main__":
    for lead in LEADS:
        run(lead)
