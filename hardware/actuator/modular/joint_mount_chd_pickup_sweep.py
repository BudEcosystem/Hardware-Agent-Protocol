"""Screen the new fixed hardware against rigid parts and dressed moving cable at every archived tick."""

import json
import numpy as np
from kit import Layout
from joint_mount_chd_cable_spans import BASE, CLAMP
from joint_mount_chd_roboflex import OD, ROOT, MIDDLE
from joint_mount_chd_cable_spans import JACKET_MM
from joint_mount_chd_root_cable import geometry as root_geometry
from joint_mount_chd_middle_cable import geometry as middle_geometry
from joint_mount_chd_root_clearance import samples, SLICES
from joint_mount_chd_swept_cable import chain, envelopes
from joint_mount_chd_pickup_mount import PROPERTIES


def run():
    folder = PROPERTIES.parent
    geom = json.loads((folder / "motion-bounds.json").read_bytes())
    fixed_high = max(b[1][2] for b in geom["foundation"].values())
    layout = Layout.read(BASE / "layout.json")
    trace = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    q = np.unique(trace, axis=0)
    groups = {}
    for name, d in geom["rigid"].items():
        if d["group"] == "0-fixed":
            continue  # invariant relative to the foundation; checked by exact booleans
        groups.setdefault(d["group"], []).append((name, np.array(d["box"])))
    cable = {}
    for index, leads, solve in [
        (0, ROOT, root_geometry),
        (1, MIDDLE, middle_geometry),
        (2, [None], None),
    ]:
        ang, inv = np.unique(q[:, index], return_inverse=True)
        for lead in leads:
            pos, rad = envelopes(ang, 20) if lead is None else samples(ang, lead, solve)
            # Replace the older 6.3 mm jacket with the actual 5.5 mm diameter.
            rad = rad + (OD - JACKET_MM) / 2
            name = (
                "wrist"
                if lead is None
                else ("root-" if index == 0 else "middle-") + str(lead.lane)
            )
            cable[name] = (
                f"{[0, 4, 8][index]}-fixed",
                pos,
                np.repeat(rad, SLICES, axis=1),
                inv,
            )
    stats = {}

    def retain(label, vals, start, names):
        t, j = np.unravel_index(vals.argmin(), vals.shape)
        value = float(vals[t, j] - fixed_high)
        if value < stats.get(label, {}).get("lower_bound_mm", np.inf):
            stats[label] = dict(
                lower_bound_mm=value,
                part=names[j],
                pose_deg=np.rad2deg(q[start + t]).tolist(),
            )

    for start in range(0, len(q), 384):
        sl = slice(start, start + 384)
        f = chain(layout, q[sl])
        for group, parts in groups.items():
            a = np.array([row[1] for row in parts])
            axes = f[group][:, 2, :3]
            center = a.mean(1)
            half = (a[:, 1] - a[:, 0]) / 2
            z = f[group][:, 2, 3, None] + axes @ center.T - abs(axes) @ half.T
            retain("rigid", z, start, [name for name, _ in parts])
        for name, (group, pos, rad, inv) in cable.items():
            xyz = pos[inv[sl]]
            z = (
                f[group][:, 2, 3, None]
                + np.einsum("nj,nij->ni", f[group][:, 2, :3], xyz)
                - rad[inv[sl]]
            )
            retain(name, z, start, [name] * z.shape[1])
    res = dict(
        ticks=len(trace),
        unique_poses=len(q),
        highest_foundation_mm=fixed_high,
        moving_rigid_parts=sum(len(v) for v in groups.values()),
        bounds=stats,
    )
    (folder / "foundation-sweep.json").write_text(json.dumps(res, indent=2) + "\n")
    if any(s["lower_bound_mm"] <= 0 for s in stats.values()):
        raise ValueError("vertical bounds overlap; refine in XY")


if __name__ == "__main__":
    run()
