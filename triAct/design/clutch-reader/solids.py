"""Exact B-rep first-article parts and pin-to-housing envelopes for two GP1S396HCPSFs."""

from pathlib import Path
import hashlib
import json
import sys
import cadquery as cq
import numpy as np
from cadquery import Vector as V

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
sys.path.insert(0, str(P.parent / "service-spindle"))
import parts as spindle
import geometry as g


def box(x0, x1, y0, y1, z0, z1):
    return spindle.box(x0, x1, y0, y1, z0, z1)


def cyl(r, length, pt, axis):
    return cq.Solid.makeCylinder(r, length, V(*pt), V(*axis))


def cone(r0, r1, length, pt, axis):
    return cq.Solid.makeCone(r0, r1, length, V(*pt), V(*axis))


def fuse(*args):
    return args[0].fuse(*args[1:]).clean()


items = {}


def add(key, name, solid, role, material, export=False):
    solid = solid.clean()
    assert solid.isValid() and len(solid.Solids()) == 1, (key, len(solid.Solids()))
    items[key] = (name, solid, role, material, export)


def fork():
    # Both features grow from the released shaft-side stem. The notch opens at
    # the free small-X edge and is accessible to wire EDM without a starter bore.
    blade = box(14.86, 18.60, 4.20 - g.SHEET / 2, 4.20 + g.SHEET / 2, 28.60, 34.32)
    blade = blade.cut(
        box(14.6, 16.34, 3.90, 4.50, g.WINDOW_Z - 0.12, g.WINDOW_Z + 0.12)
    )
    web = box(17.76, 18.60, 1.12, 4.32, 31.65, 32.65)
    return fuse(spindle.fork(), web, blade)


def bracket():
    foot = box(11.85, 16.65, 2.65, 11.30, 21.35, 23.82)
    spine = box(10.72, 12.75, 7.05, 9.72, 21.35, 36.30)
    # Keep the back face relieved 0.45 except at the two mounting holes;
    # soldered leads at the outer edge have a continuous path out.
    support = fuse(
        foot,
        spine,
        *[cyl(1.20, 0.48, (12.72, y, z), (1, 0, 0)) for y, z in g.HEAD_HOLES],
    )
    for x, y in g.FOOT_HOLES:
        support = support.cut(cyl(0.825, 2.8, (x, y, 21.20), (0, 0, 1)))
    for y, z in g.HEAD_HOLES:
        support = support.cut(cyl(0.825, 3, (10.5, y, z), (1, 0, 0)))
    return support


def tx_screw(y, z):
    # ISO-style cheese head envelope and actual screwdriver slot. Purchase check sheet controls dimensions.
    body = fuse(
        cyl(0.8, 3.0, (11.0, y, z), (1, 0, 0)), cyl(1.50, 1.00, (14.0, y, z), (1, 0, 0))
    )
    return body.cut(box(14.55, 15.02, y - 0.20, y + 0.20, z - 1.60, z + 1.60))


def floor_screw(x, y):
    z = 19.56
    s = fuse(
        cone(1.50, 0.80, 0.70, (x, y, z), (0, 0, 1)),
        cyl(0.80, 3.32, (x, y, z + 0.68), (0, 0, 1)),
    )
    return s.cut(box(x - 0.20, x + 0.20, y - 1.6, y + 1.6, z - 0.01, z + 0.32))


def board():
    s = box(13.2, 14.0, 1.90, 10.90, 27.70, 36.70)
    for y, z in g.HEAD_HOLES:
        s = s.cut(cyl(0.86, 1.0, (13.1, y, z), (1, 0, 0)))
    return s


def optic(z):
    # Flat pads are included as separate metal geometry in the routed electrical board.
    # Datasheet top normal +X, long axis Y, 0.12-mm slit parallel to travel Z.
    dev = box(14.0, 15.60, 4.20 - 1.13, 4.20 + 1.13, z - 0.70, z + 0.70)
    return dev.cut(box(14.44, 15.61, 3.60, 4.80, z - 0.72, z + 0.72))


def build():
    add("CR01", "Integral coded selector fork", fork(), "fork", "17-4 PH", True)
    add("CR02", "Tapping bracket", bracket(), "fixed", "6061-T6", True)
    add("PCB", "Rigid sensor card", board(), "fixed", "FR4")
    for i, (y, z) in enumerate(g.HEAD_HOLES, 1):
        add(f"H{i}", "Head screw " + str(i), tx_screw(y, z), "fixed", "stainless")
    for i, (x, y) in enumerate(g.FOOT_HOLES, 1):
        add(f"D{i}", "Deck screw " + str(i), floor_screw(x, y), "fixed", "stainless")
    for n, z in zip(("ENG", "REL"), g.HEAD_Z):
        add(n, n + " GP1S396HCPSF", optic(z), "fixed", "optical mould")


def export():
    build()
    mesh = {}
    rows = {}
    v, f = fork().cut(spindle.fork()).tessellate(0.012, 0.10)
    np.savez_compressed(
        P / "cad/extension.npz", v=np.asarray([a.toTuple() for a in v]), f=np.array(f)
    )
    for key, (name, s, role, mat, exp) in items.items():
        vertices, faces = s.tessellate(0.012, 0.10)
        v = np.array([vv.toTuple() for vv in vertices])
        f = np.asarray(faces)
        mesh[key + "v"] = v
        mesh[key + "f"] = f
        r = rows[key] = {
            "name": name,
            "role": role,
            "material": mat,
            "bounds_mm": [v.min(0).tolist(), v.max(0).tolist()],
            "volume_mm3": s.Volume(),
        }
        if exp:
            dest = P / "cad" / (key + ".step")
            cq.exporters.export(s, str(dest))
            check = cq.importers.importStep(str(dest)).val()
            assert (
                check.isValid()
                and len(check.Solids()) == 1
                and abs(check.Volume() - s.Volume()) < 0.0003
            )
            r["sha256"] = hashlib.sha256(dest.read_bytes()).hexdigest()
    np.savez_compressed(P / "cad/native-meshes.npz", **mesh)
    (P / "cad/parts.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    export()
