"""Continuous 360-degree bound around each seated coupling, using actual triangular surfaces."""

from pathlib import Path
import sys
import json
import numpy as np
import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import verify as a  # noqa: E402

parts, _ = a.c.gather()
st = a.c.stationdata()


def clip(points, z, low):
    out = []
    for i, u in enumerate(points):
        v = points[(i + 1) % len(points)]
        ok = (u[2] >= z) if low else (u[2] <= z)
        other = (v[2] >= z) if low else (v[2] <= z)
        if ok:
            out.append(u)
        if ok != other:
            out.append(u + (v - u) * ((z - u[2]) / (v[2] - u[2])))
    return out


def minimum_xy(points):
    xy = np.array(points)[:, :2]
    b = np.roll(xy, -1, axis=0)
    edges = b - xy
    proj = np.clip(
        -np.sum(xy * edges, axis=1) / np.maximum(np.sum(edges * edges, axis=1), 1e-22),
        0,
        1,
    )
    cross = xy[:, 0] * b[:, 1] - xy[:, 1] * b[:, 0]
    if abs(sum(cross)) > 1e-9 and (np.all(cross >= 0) or np.all(cross <= 0)):
        return 0.0
    return np.linalg.norm(xy + proj[:, None] * edges, axis=1).min()


def bound(m, rotating, fixed):
    # Moving meshes give an outer radius in each half-mm slab; including an
    # entire triangle's max radius in every intersected slab is conservative.
    dz = 0.5
    z0 = -28
    z1 = 20
    grid = np.arange(z0, z1 + 0.001, dz)
    maxr = np.zeros(len(grid) - 1)
    for p in rotating:
        xyz = (p.xyz - m[:3, 3]) @ m[:3, :3]
        t = xyz[p.faces]
        z = t[:, :, 2]
        r = np.hypot(t[:, :, 0], t[:, :, 1]).max(1)
        assert z.min() > z0 and z.max() < z1
        for i, (low, high) in enumerate(zip(grid[:-1], grid[1:])):
            anyr = r[(z.min(1) <= high) & (z.max(1) >= low)]
            if len(anyr):
                maxr[i] = max(maxr[i], anyr.max())
    # Inflate the moving envelope by +/-0.20 axially AND 0.20 radially. Check
    # exact closest radius of each stationary triangle clipped to each slab.
    reserve = 0.20
    lowest = 1e6
    worst = None
    for p in fixed:
        xyz = (p.xyz - m[:3, 3]) @ m[:3, :3]
        t = xyz[p.faces]
        z = t[:, :, 2]
        for i, (low, high) in enumerate(zip(grid[:-1], grid[1:])):
            if not maxr[i]:
                continue
            lo, hi = low - reserve, high + reserve
            tri = t[(z.min(1) <= hi) & (z.max(1) >= lo)]
            if not len(tri):
                continue
            for tr in tri:
                poly = clip(clip(tr, lo, True), hi, False)
                if not poly:
                    continue
                gap = float(minimum_xy(poly) - maxr[i] - reserve)
                if gap < lowest:
                    lowest = gap
                    worst = (p.name, float(low), float(high))
    return {
        "continuous_extra_clearance_checked_mm": reserve,
        "smallest_radial_residual_after_extra_clearance_mm": round(lowest, 5),
        "stationary_part_and_source_z_slab": worst,
        "pass": lowest > 0,
    }


out = {}
for name, (_, m) in st.items():
    if name == "Condenser height":
        continue
    own = [p for p in parts if p.instance_root == name]
    cups = [
        p
        for p in own
        if any(p.name.startswith(s + " • ") for s in ("small", "coarse", "fine"))
    ]
    new = [p for p in own if p.name in a.patch.NEW[1:]]
    assert len(cups) == 12 and len(new) == 4, (name, len(cups), len(new))
    out[name] = bound(m, cups, new)
    print(name, out[name], flush=True)
assert all(d["pass"] for d in out.values())
(HERE / "review/rotation.json").write_text(
    json.dumps(
        {
            "sha256": a.sha(Path(bpy.data.filepath)),
            "interval_deg": [0, 360],
            "slab_mm": 0.5,
            "rotating_members": "All twelve seated cup/cuff/keeper members",
            "stations": out,
        },
        indent=2,
    )
    + "\n"
)
