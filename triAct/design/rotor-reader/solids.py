"""Parametric motor-side witness first-article solids, in the cartridge's fixed frame."""

from pathlib import Path
import json, math
import cadquery as cq
import numpy as np

P = Path(__file__).resolve().parent
X = -15.50
CUBE = 1.5875
ZMAG = 20.910
AT = [
    (
        X + i * 2.30 * math.cos(math.radians(33)),
        j * 2.30 * math.sin(math.radians(33)),
        i,
        j,
    )
    for i in (-1, 1)
    for j in (-1, 1)
]
SCREWS = [(-21.04, -5.27), (-12.60, -9.03)]


def box(a, b, c, d, e, f):
    return cq.Solid.makeBox(b - a, d - c, f - e, cq.Vector(a, c, e))


def cylinder(x, y, z, r, h, axis=(0, 0, 1)):
    return cq.Solid.makeCylinder(r, h, cq.Vector(x, y, z), cq.Vector(*axis))


def unite(*items):
    v = items[0]
    for w in items[1:]:
        v = v.fuse(w)
    return v.clean()


def hexagon(x, y, z, af, h):
    return (
        cq.Workplane("XY", origin=(x, y, z))
        .polygon(6, af * 2 / math.sqrt(3))
        .extrude(h)
        .val()
    )


def slots(s, z0, z1):
    for x, y, *_ in AT:
        s = s.cut(box(x - 0.830, x + 0.830, y - 0.830, y + 0.830, z0, z1))
    return s


def shaft():
    s = cylinder(X, 0, 20.990, 0.750, 29.35 - 20.990)
    s = s.cut(box(X + 0.575, X + 2, -2, 2, 20, 22.96))
    return s.cut(cylinder(X - 1, 0, 21.735, 0.225, 2, (1, 0, 0))).clean()


def carrier():
    # The rolled lip is shown in its final position. The shop forms it after
    # inserting the nonmagnetic keeper with the four cubes correctly oriented.
    s = cylinder(X, 0, 20.645, 3.78, 22.775 - 20.645)
    s = s.cut(cylinder(X, 0, 20.59, 3.42, 0.27)).cut(cylinder(X, 0, 20.70, 3.56, 0.15))
    s = slots(s, 20.84, 22.546)
    d = cylinder(X, 0, 20.680, 0.753, 2.21).cut(box(X + 0.578, X + 2, -2, 2, 20, 23))
    s = s.cut(d).cut(cylinder(X - 3.81, 0, 21.735, 0.231, 7.10, (1, 0, 0)))
    s = s.cut(cylinder(X - 3.68, 0, 21.735, 0.340, 0.19, (1, 0, 0)))
    return s.clean()


def keeper():
    return cylinder(X, 0, 20.700, 3.53, 0.150)


def pin():
    return unite(
        cylinder(X - 3.62, 0, 21.735, 0.225, 6.85, (1, 0, 0)),
        cylinder(X - 3.65, 0, 21.735, 0.325, 0.13, (1, 0, 0)),
    )


def screw(x, y, z, d, l):
    r = d / 2
    h = 0.29 if d < 1 else 0.52
    head = 0.73 if d < 1 else 1.30
    s = unite(
        cq.Solid.makeCone(head, r, h, cq.Vector(x, y, z)),
        cylinder(x, y, z + h, r, l - h),
    )
    return s.cut(
        box(x - head - 1, x + head + 1, y - 0.09, y + 0.09, z - 0.01, z + 0.10)
    ).clean()


def cassette():
    # Card captured on ledge with four corner lips of the stationary deck above.
    p = unite(
        box(-20.35, -11.54, -8.15, 5.72, 18.39, 19.59),
        cylinder(*SCREWS[0], 18.39, 1.75, 1.88),
        cylinder(*SCREWS[1], 18.39, 1.75, 1.88),
    )
    p = p.cut(box(-19.78, -11.92, -7.56, 5.08, 18.70, 22))
    p = p.cut(box(-19.20, -12.45, -7.03, 4.48, 18.20, 19.0))
    p = p.cut(box(-19.45, -11.54, 4.35, 6.25, 18.78, 21.0))
    p = p.cut(box(-17.2, -13.8, -7.68, -7.15, 19.23, 20.0))
    for x, y in SCREWS:
        p = p.cut(cylinder(x, y, 18.32, 0.78, 4)).cut(
            cq.Solid.makeCone(1.30, 0.78, 0.52, cq.Vector(x, y, 18.39))
        )
    p = unite(p, box(-20.30, -19.82, 5.36, 7.25, 19.23, 19.68))
    return (
        p.cut(cylinder(0, 0, 17.0, 12.02, 3.3))
        .intersect(cylinder(0, 0, 18.30, 23.02, 2.0))
        .clean()
    )


def floor_window():
    # Cuts made from below retain the original deck elsewhere. Relief inside the
    # rectangular outline deliberately separates adjacent card parts from PETG.
    pocket = unite(
        box(-20.41, -11.48, -8.21, 5.78, 17.8, 19.63),
        box(-19.25, -11.75, -5.79, 4.93, 19.23, 20.75),
        box(-19.56, -11.83, -7.72, -2.42, 19.23, 21.25),
        cylinder(X, 0, 19.20, 4.12, 4.03),
        box(-19.30, -11.62, 3.35, 6.12, 19.23, 20.65),
    )
    for x, y in SCREWS:
        pocket = unite(
            pocket,
            cylinder(x, y, 18.20, 1.79, 2.10),
            cylinder(x, y, 20, 0.79, 2.5),
            hexagon(x, y, 20.35, 3.09, 2.8),
        )
    for x in (-20.06,):
        pocket = unite(pocket, box(x - 0.31, x + 0.31, 5.29, 7.41, 19.18, 19.75))
    return pocket


DIRECTION = np.array([-12.0, math.sqrt(26**2 - 12**2), 0.0]) / 26


def radial(r0, length, radius):
    pt = DIRECTION * r0 + np.array([0, 0, 28.0])
    return cylinder(*pt, radius, length, tuple(DIRECTION))


def grommet():
    outer = unite(
        radial(23.06, 0.72, 3.05),
        radial(23.76, 2.40, 2.18),
        radial(26.00, 0.98, 3.05),
        radial(26.93, 3.07, 2.05),
    )
    return outer.cut(radial(22.9, 7.3, 1.51)).clean()


def bore():
    return radial(20.0, 10.0, 2.24)


def parts():
    a = {}

    def add(k, label, group, shape, material):
        assert shape.isValid() and len(shape.Solids()) == 1, (k, len(shape.Solids()))
        a[k] = (label, group, shape, material)

    add("RR01", "D-keyed cross-drilled motor shaft", "shaft", shaft(), "steel")
    add("RR02", "Four-pocket keyed rotor carrier", "rotor", carrier(), "bronze")
    add("RR03", "Captive nonmagnetic magnet cover", "rotor", keeper(), "bronze")
    add("RR04", "Captured transverse rotor pin", "rotor", pin(), "bronze")
    for i, (x, y, pol, j) in enumerate(AT):
        add(
            f"B{i + 1}",
            f"N42 cube {i + 1}, {'N' if pol == 1 else 'S'} to +Z",
            "rotor",
            box(
                x - CUBE / 2,
                x + CUBE / 2,
                y - CUBE / 2,
                y + CUBE / 2,
                ZMAG,
                ZMAG + CUBE,
            ),
            "magnet" if pol == 1 else "opposite",
        )
    for i, (x, y, *_) in enumerate(AT):
        add(
            f"SH{i + 1}",
            f"Captive bed shim {i + 1}",
            "rotor",
            box(x - 0.72, x + 0.72, y - 0.72, y + 0.72, 20.85, ZMAG),
            "polymer",
        )
    add("RR05", "Underside reader cassette", "fixed", cassette(), "polymer")
    for i, (x, y) in enumerate(SCREWS):
        add(
            f"F{i + 1}",
            f"M1.4 cassette screw {i + 1}",
            "fixed",
            screw(x, y, 18.39, 1.4, 3.0),
            "steel",
        )
        add(
            f"N{i + 1}",
            f"Captive M1.4 cassette nut {i + 1}",
            "fixed",
            hexagon(x, y, 20.35, 3.0, 1.2).cut(cylinder(x, y, 20.34, 0.71, 1.24)),
            "steel",
        )
    add(
        "JKT",
        "Sensor jacket inside cord grip",
        "fixed",
        radial(23.20, 6.80, 1.50).cut(radial(23.19, 6.83, 1.37)),
        "elastomer",
    )
    add("RR06", "Captured sensor cord grommet", "fixed", grommet(), "elastomer")
    add(
        "PCB",
        "Rotor reader substrate",
        "head",
        box(-19.70, -12.00, -7.48, 5.00, 18.70, 19.30),
        "pcb",
    )
    return a


def build():
    d = P / "cad"
    d.mkdir(exist_ok=True)
    a = parts()
    rows = {}
    meshes = {}
    for k, (label, group, s, mat) in a.items():
        if k.startswith("RR"):
            path = d / (k + ".step")
            cq.exporters.export(s, str(path))
            assert cq.importers.importStep(str(path)).val().isValid()
        vv, ff = s.tessellate(0.008, 0.07)
        meshes[k + "v"] = np.array([p.toTuple() for p in vv])
        meshes[k + "f"] = np.asarray(ff)
        rows[k] = {
            "label": label,
            "group": group,
            "material": mat,
            "volume_mm3": s.Volume(),
        }
    for k, s in {
        "bezel_relief": unite(
            box(-20.62, -11.27, -8.44, 5.99, 18.01, 19.10),
            *[cylinder(x, y, 18.01, 2.02, 1.1) for x, y in SCREWS],
        ),
        "shell_bore": bore(),
        "floor_cut": floor_window(),
        "floor_bosses": unite(*[cylinder(x, y, 19.50, 1.95, 2.46) for x, y in SCREWS]),
    }.items():
        vv, ff = s.tessellate(0.008, 0.07)
        meshes[k + "v"] = np.array([p.toTuple() for p in vv])
        meshes[k + "f"] = np.asarray(ff)
    np.savez_compressed(d / "shapes.npz", **meshes)
    (d / "parts.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    build()
