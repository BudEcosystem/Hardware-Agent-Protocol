"""Enclose relaxed cabinet leads and support hardware through all archived arm motions."""

import json
import numpy as np

from joint_mount_chd_cabinet import LANES, JACKET_MM
from joint_mount_chd_cabinet_guide import DEST, route
from joint_mount_chd_cabinet_elastic import mesh
from joint_mount_chd_cabinet_clearance import envelope, PANEL_HIGH, PANEL_LOW
from joint_mount_chd_root_clearance import samples
from joint_mount_chd_root_cable import BASE, CLAMP, LEADS, geometry
from joint_mount_chd_middle_clearance import installed_bounds
from joint_mount_chd_middle_cable import LEADS as MIDDLE, geometry as mid_geometry
from joint_mount_chd_swept_cable import chain, envelopes, box_distance
from kit import Layout


def run(directory=DEST, jacket_mm=JACKET_MM, tray_box=None):
    layout = Layout.read(BASE / "layout.json")
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    ds, _, _ = mesh(80, route)
    end = np.argmin(abs(ds.cumsum() - route(0)[0].length / 1000)) + 1
    cases = json.loads((directory / "guided-elastic.json").read_bytes())
    valid = [r for r in cases if r["n"] == 80 and "error" not in r]
    low = np.full((len(ds), 2), np.inf)
    high = -low
    r = np.zeros(len(ds))
    with np.load(directory / "guided-curves.npz") as data:
        for case in valid:
            delta = case["free_delta_mm"]
            key = f"{case['natural_shape'] == 'formed'}-{case['EI_Nm2']}-{delta}"
            pts = data[key] * [-1000, 1000]
            length = ds.copy() * 1000
            length[end:] *= 1 + delta / length[end:].sum()
            r = np.maximum(
                r, jacket_mm / 2 + length**2 / (8 * case["min_bend_radius_mm"])
            )
            low = np.minimum(low, np.minimum(pts[:-1], pts[1:]))
            high = np.maximum(high, np.maximum(pts[:-1], pts[1:]))
    # Extend the cover through the carrier and sheet.
    last = route(0)[-1]
    low = np.vstack([low, np.minimum(last.start, last.at(1))[[0, 2]]])
    high = np.vstack([high, np.maximum(last.start, last.at(1))[[0, 2]]])
    r = np.r_[r, jacket_mm / 2]
    # The four channels share one planar shape family. The Y extent includes them all.
    lo = np.c_[low[:, 0], np.full(len(low), min(LANES)), low[:, 1]]
    hi = np.c_[high[:, 0], np.full(len(high), max(LANES)), high[:, 1]]
    # Freshly reread exact guide solids; constituent boxes avoid filling holes between ties.
    boxes = json.loads((DEST / "component-boxes.json").read_bytes())
    guide_lo = np.array([x["lo"] for x in boxes])
    guide_hi = np.array([x["hi"] for x in boxes])
    solids = installed_bounds()
    acc = {}
    for group, items in solids.items():
        bs = []
        for name, a, b in items:
            if name.startswith("clamp-0-"):
                a, b = np.array([-b[1], a[0], a[2]]), np.array([-a[1], b[0], b[2]])
            bs.append((a, b))
        a, b = np.array(bs).transpose(1, 0, 2)
        acc[group] = (
            (a + b) / 2,
            (b - a) / 2,
            np.full_like(a, np.inf),
            np.full_like(b, -np.inf),
        )
    for i in range(0, len(q), 2048):
        f = chain(layout, q[i : i + 2048])
        for key, (c, h, a, b) in acc.items():
            t = f[key]
            rot = t[:, :3, :3].transpose(0, 2, 1)
            centers = c @ rot + t[:, None, :3, 3]
            half = h @ abs(rot)
            np.minimum(a, (centers - half).min(0), out=a)
            np.maximum(b, (centers + half).max(0), out=b)
    rigid = []
    for group, (_, _, a, b) in acc.items():
        for (name, *_), left, right in zip(solids[group], a, b):
            gap = box_distance(lo, hi, left, right) - r
            rigid.append(
                dict(
                    name=name,
                    group=group,
                    first_arc_mm=gap[:end].min(),
                    free_mm=gap[end:].min(),
                    guide_mm=box_distance(guide_lo, guide_hi, left, right).min(),
                    panel_mm=box_distance(PANEL_LOW, PANEL_HIGH, left, right),
                )
            )
            if tray_box is not None:
                rigid[-1]["terminal_tray_mm"] = box_distance(*tray_box, left, right)
    moving = {}
    for j, leads, solve in [
        (0, LEADS, geometry),
        (1, MIDDLE, mid_geometry),
        (2, [None], None),
    ]:
        angles, ix = np.unique(q[:, j], return_inverse=True)
        for lead in leads:
            p, rad = samples(angles, lead, solve) if lead else envelopes(angles, 20)
            a, b, s = envelope(p, rad, ix, q, f"{(0, 4, 8)[j]}-fixed", layout)
            gap = box_distance(lo[:, None], hi[:, None], a, b) - r[:, None] - s
            guides = box_distance(guide_lo[:, None], guide_hi[:, None], a, b) - s
            moving[f"J{j + 1} lane {lead.lane if lead else 4}"] = dict(
                feed_mm=gap.min(),
                guide_mm=guides.min(),
                panel_mm=(box_distance(a, b, PANEL_LOW, PANEL_HIGH) - s).min(),
            )
            if tray_box is not None:
                moving[f"J{j + 1} lane {lead.lane if lead else 4}"][
                    "terminal_tray_mm"
                ] = (box_distance(a, b, *tray_box) - s).min()
    report = dict(
        samples=len(q),
        shape_cases=len(valid),
        elements=len(ds),
        first_arc_elements=int(end),
        rigid=rigid,
        moving=moving,
    )
    (directory / "guided-sweep.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
