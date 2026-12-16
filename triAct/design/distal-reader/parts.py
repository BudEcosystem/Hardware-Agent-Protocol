"""Create nominal custom solids and purchased-part envelopes with CadQuery 2.6."""

from pathlib import Path
import json
import cadquery as cq
import numpy as np
from geometry import SOURCES, uvw, world

P = Path(__file__).resolve().parent


def V(v):
    return cq.Vector(*map(float, v))


parts = {}


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, (x0, y0, z0))


def cyl(a, b, r):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return cq.Solid.makeCylinder(
        r, float(np.linalg.norm(b - a)), V(a), V((b - a) / np.linalg.norm(b - a))
    )


def bar(a, b, r):
    return cyl(a, b, r).fuse(cq.Solid.makeSphere(r, V(a)), cq.Solid.makeSphere(r, V(b)))


def join(*items):
    return items[0].fuse(*items[1:]).clean()


def part(st, name, shape, mat, group="fixed", make=False):
    assert shape.isValid() and shape.Volume() > 0, (st, name)
    if make:
        assert len(shape.Solids()) == 1, (name, len(shape.Solids()))
    parts[st + " | " + name] = (shape, mat, group, make)


def holes_xy(centres, z0, z1, r):
    return [cyl((x, y, z0), (x, y, z1), r) for x, y in centres]


# AX07. The host shaft is 2.8 mm diameter; the pair of spring fingers grips the stem,
# independently of the tip socket. Loaded envelope; deburr, line, and spring/set on a gauge.
a = np.array([15.0, -8.0, 0.0]) / 17
m = np.array([23.0, -34 - 8 * 8 / 15, 117.0])
lo, hi = m - 1.5 * a, m + 1.5 * a
outer = cyl(lo, hi, 2.1).cut(cyl(lo - a * 0.1, hi + a * 0.1, 1.4))
spring = outer.cut(box(12, 35, -50, -33, 118.04, 121))
stem = bar(m + [0, -1.2, -1.35], (23, -45.0, 114.25), 0.70)
tab = box(20.05, 25.95, -48.95, -43.05, 113.42, 114.20)
part(
    "iris",
    "Lever spring saddle and flag",
    join(spring, stem, tab),
    "metal",
    "iris_move",
    True,
)
# Fixed references are independently attached to the EXISTING front collar halves with a
# tab on its forward projection, no sensor reaction through the cable or pin.
rail = join(
    box(9.7, 39.15, -59.5, -56.0, 114.10, 116.1),
    *[box(x - 2.95, x + 2.95, -59.95, -54.05, 113.42, 114.19) for x in (13, 36)],
    bar((-2, -59, 128.7), (0, -60.8, 116.1), 1.05),
    bar((0, -60.8, 116.1), (12, -58.0, 115.3), 1.13),
    box(-3.83, -0.3, -59.6, -57.12, 127.04, 131.41),
    box(-3.80, -0.34, -57.28, -52.55, 127.04, 127.62),
    box(-3.80, -0.34, -57.28, -52.55, 130.78, 131.41),
    bar((37.8, -57.15, 115.2), (40.8, -41, 115.15), 1.05),
    box(38.05, 43.95, -43.95, -38.05, 113.42, 114.2),
)
part("iris", "Reference rail and collar shoe", rail, "frame", "iris_lift", True)
part(
    "iris",
    "Removable collar adhesive film",
    box(-3.90, -0.4, -57.12, -56.98, 127.69, 130.56),
    "white",
    "iris_lift",
)
# AX08. An integral formed sheet catches the original shaft between OEM chamber and both
# retrofit jaws. An optical plate at y=-33 can travel axially without touching either jaw.
eye = cyl((30.60, -21, 264), (31.30, -21, 264), 3.05).cut(
    cyl((30.45, -21, 264), (31.45, -21, 264), 2.1)
)
eye = eye.cut(box(30.45, 31.45, -19.35, -16.7, 262.65, 265.35))
leaf = join(
    eye,
    box(30.60, 31.30, -32.86, -23.0, 263.25, 264.75),
    box(30.6, 37.95, -32.99, -32.29, 263.25, 264.75),
    box(32.05, 37.95, -32.99, -32.27, 261.05, 266.95),
)
part("beam", "Selector shaft spring and formed flag", leaf, "metal", "beam_move", True)
refs = join(
    box(32.85, 58.05, -32.98, -31.28, 276.15, 278.15),
    *[box(x - 2.95, x + 2.95, -32.98, -32.2, 274.05, 279.95) for x in (36, 55)],
    bar((57, -30.75, 277.4), (66, -30.0, 282.6), 1.10),
    bar((66, -30.0, 282.6), (69, -33, 290), 1.22),
    bar((60.5, -30.10, 278.95), (60.8, -30.10, 258), 1.14),
    bar((60.8, -30.1, 258), (55, -31.10, 258), 1.02),
    box(52.05, 57.95, -32.98, -31.62, 255.05, 260.95),
)
# Split reversible carrier on rectangular land of existing B07. Nominal hard faces,
# replaceable upper/lower pads for finish and grip, two actual tie screws.
holes = [(43.0, -14.30), (49.5, -6.15)]
bdetail = join(
    box(40.0, 52.5, -16.20, -3.85, 291.22, 293.4),
    bar((48, -10.7, 294.1), (82, -15.8, 292.2), 2),
    bar((82, -15.8, 292.2), (82, -102.0, 292.2), 2),
    bar((82, -102.0, 292.2), world("beam", 17, 0, -9.4), 2),
    bar((69, -33, 290), (82, -33, 292.2), 1.45),
    refs,
)
part(
    "beam",
    "Photo arm bridge cradle and reference rail",
    bdetail.cut(*holes_xy(holes, 290, 295, 1.12)),
    "frame",
    "fixed",
    True,
)
part(
    "beam",
    "Removable lower clamp pad",
    box(40.5, 52.0, -12.56, -8.79, 288.02, 288.20),
    "rubber",
)
part(
    "beam",
    "Removable upper clamp pad",
    box(40.5, 52.0, -12.56, -8.79, 291.05, 291.22),
    "rubber",
)
part(
    "beam",
    "Photo arm lower jaw",
    box(40, 52.5, -16.20, -3.85, 286.22, 288.02).cut(*holes_xy(holes, 285, 289, 1.10)),
    "metal",
    "fixed",
    True,
)
for i, (x, y) in enumerate(holes):
    part(
        "beam",
        "Clamping M2 screw " + str(i + 1),
        join(
            cyl((x, y, 284.55), (x, y, 293.42), 0.99),
            cyl((x, y, 293.38), (x, y, 294.98), 1.76),
        ),
        "hardware",
    )
    part(
        "beam",
        "Clamping M2 nut " + str(i + 1),
        cq.Workplane("XY")
        .polygon(6, 4.45)
        .extrude(1.56)
        .val()
        .translate((x, y, 284.66))
        .cut(cyl((x, y, 284.5), (x, y, 286.3), 0.83)),
        "hardware",
    )


# Each removable camera mounts to a saddle; these are nominal routing envelopes of
# commercial parts. U=long PCB, D points from lens towards target.
def orient(shape, st):
    e, u, v, n = uvw(st)
    m = cq.Plane(V(e), V(u), V(n)).location
    return shape.located(m)


for st in SOURCES:

    def attach(name, shape, mat, group="fixed", make=False):
        part(st, name, orient(shape, st), mat, group, make)

    slots = [(-19.6, -2.1), (30.6, -2.1)]
    pcb = box(-29.60, 32.40, -4.50, 4.50, -6.22, -5.22)
    L = cyl((-20.30, -2.10, -7), (-20.30, -2.10, -5), 1.2).fuse(
        cyl((-18.90, -2.10, -7), (-18.90, -2.10, -5), 1.2),
        box(-20.3, -18.9, -3.3, -0.9, -7, -5),
    )
    U = cyl((30.6, 1.55, -7), (30.6, 1.55, -5), 1.2).fuse(
        cyl((30.6, 2.55, -7), (30.6, 2.55, -5), 1.2),
        box(29.4, 31.8, 1.55, 2.55, -7, -5),
    )
    attach(
        "UB0240 nominal slotted PCB",
        pcb.cut(L, U, *holes_xy(slots[1:], -7, -5, 1.2)),
        "pcb",
    )
    attach(
        "Autofocus lens package",
        join(
            box(-4.15, 4.15, -4.15, 4.15, -5.22, -2.15),
            cyl((0, 0, -2.2), (0, 0, -0.21), 3.62),
        ),
        "black",
    )
    attach("Optical window", cyl((0, 0, -0.23), (0, 0, 0), 2.54), "glass")
    attach("Micro harness header", box(-29.2, -22.9, -3.05, 3.05, -5.21, -2.6), "white")
    attach(
        "Cable termination boot",
        join(
            box(-32.9, -29.00, -2.75, 2.75, -5.02, -2.70),
            cyl((-37, 0, -3.9), (-32, 0, -3.9), 1.65),
        ),
        "black",
    )
    boardholes = holes_xy(slots, -11.2, -4, 1.02)
    saddle = join(
        box(-30.3, 33.4, -5.12, 5.12, -10.8, -8.8),
        *[cyl((x, y, -8.85), (x, y, -6.22), 1.95) for x, y in slots],
        box(-30.3, -29.84, -5.12, 5.12, -9.0, -6.5),
        box(32.6, 33.4, -5.12, 5.12, -9.0, -6.43),
        box(5, 11, 4.15, 9.9, -10.50, -8.78),
    )
    led = cyl((8, 7, -9.12), (8, 7, -8.32), 2.72).fuse(
        cyl((8, 7, -8.4), (8, 7, -5.0), 2.5), cq.Solid.makeSphere(2.5, (8, 7, -5.0))
    )
    attach("Diffused five mm illuminator", led, "light")
    guide = cyl((-39.0, 0, -3.9), (-37.0, 0, -3.9), 2.30).cut(
        cyl((-39.2, 0, -3.9), (-36.8, 0, -3.9), 1.55),
        box(-39.2, -36.8, -0.90, 0.90, -2.71, -1.2),
    )
    saddle = join(
        saddle,
        box(-39.3, -29.5, -2.4, 2.4, -10.58, -8.85),
        box(-39.0, -37, -1.2, 1.2, -9.0, -6.0),
        guide,
    ).cut(*boardholes, cyl((8, 7, -11.1), (8, 7, -8.44), 2.56))
    attach("Board and lamp saddle", saddle, "frame", "fixed", True)
    for i, (x, y) in enumerate(slots):
        attach(
            "M2 board bolt " + str(i + 1),
            join(
                cyl((x, y, -12.55), (x, y, -5.22), 0.97),
                cyl((x, y, -5.22), (x, y, -3.8), 1.72),
            ),
            "hardware",
        )
        attach(
            "M2 board nut " + str(i + 1),
            cq.Workplane("XY")
            .polygon(6, 4.45)
            .extrude(1.57)
            .val()
            .translate((x, y, -12.38))
            .cut(cyl((x, y, -12.5), (x, y, -10.6), 0.84)),
            "hardware",
        )
# Removable adhesive foot on the flat lamp-housing roof. Lens and cast stay stationary.
foot = join(
    box(18, 46, -104, -87, 38.65, 41.0),
    bar((22, -98, 40.3), world("iris", -9, 0, -9.95), 2.1),
    bar((42, -98, 40.3), world("iris", 19, 0, -9.95), 2.1),
)
part("iris", "Lamp housing bipod foot", foot, "frame", "fixed", True)
part(
    "iris",
    "Pull-tab removable foot film",
    box(18.1, 45.9, -103.9, -87.1, 38.49, 38.65),
    "rubber",
)
# Local soldered flexible tails to first restraint. Remaining USB cord installation
# depends on the host computer location; no particular external hub is presumed.
for st in SOURCES:
    a = world(st, -37, 0, -3.9)
    b = world(st, -41, 0, -3.9)
    if st == "iris":
        c = (-25, -96, 60)
        d = (-33, -97, 48)
    else:
        c = (67, -92.5, 218)
        d = (68, -91, 211)
    part(
        st,
        "USB proximal cable",
        join(bar(a, b, 1.42), bar(b, c, 1.42), bar(c, d, 1.42)),
        "black",
    )
# Union each local board cradle to its supported structure. This machine/print datum is
# continuous; no unsupported butt contact between the purchased camera and a steel tube.
for st, name in [
    ("iris", "Lamp housing bipod foot"),
    ("beam", "Photo arm bridge cradle and reference rail"),
]:
    a = parts.pop(st + " | Board and lamp saddle")[0]
    b = parts.pop(st + " | " + name)[0]
    part(st, name, join(a, b), "frame", "fixed", True)
D = P / "cad"
D.mkdir(exist_ok=True)
ds = {}
rows = []
ass = cq.Assembly(name="Distal control readers")
for i, (name, (s, mat, grp, make)) in enumerate(parts.items()):
    v, f = s.tessellate(0.015, 0.12)
    ds[f"{i}v"] = np.array([p.toTuple() for p in v], dtype="f4")
    ds[f"{i}f"] = np.array(f, dtype="i4")
    rows.append(
        dict(name=name, material=mat, motion=grp, custom=make, volume_mm3=s.Volume())
    )
    if make:
        ass.add(s, name=name.replace(" | ", " - "))
np.savez_compressed(D / "geometry.npz", **ds)
(D / "manifest.json").write_text(json.dumps(rows, indent=2) + "\n")
cq.exporters.export(ass.toCompound(), str(D / "Distal reader custom parts.step"))
print(len(parts), "parts")
