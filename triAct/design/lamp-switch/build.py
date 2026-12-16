"""Make the fixture in rocker coordinates; leave the OEM panel and wiring intact."""

import json
import math
import cadquery as cq
from cadquery import Vector as V
import numpy as np
from geometry import (
    DRIVE_R,
    HORN_H,
    ORIGIN,
    P,
    PAD_X,
    PARK_TIP,
    SECTION,
    SENSOR_X,
    TIP_R,
    surface,
)

DEST = P / "cad"
parts = []
COLORS = {
    "metal": (0.44, 0.50, 0.50),
    "dark": (0.09, 0.14, 0.15),
    "pad": (0.14, 0.19, 0.17),
    "brass": (0.65, 0.48, 0.24),
    "ivory": (0.85, 0.83, 0.72),
    "green": (0.13, 0.37, 0.29),
    "blue": (0.15, 0.31, 0.50),
}


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def cyl(x, y, z, r, h, axis=(0, 0, 1)):
    return cq.Solid.makeCylinder(r, h, V(x, y, z), V(*axis))


def ring(x, y, z, ro, ri, h, axis=(0, 0, 1)):
    return cyl(x, y, z, ro, h, axis).cut(cyl(x, y, z, ri, h, axis))


def plate(profile, y, thick):
    poly = cq.Wire.makePolygon([V(x, y, z) for x, z in profile], close=True)
    return cq.Solid.extrudeLinear(poly, [], V(0, thick, 0))


def put(name, s, group="fixed", mat="metal"):
    s = s.clean()
    assert s.isValid() and len(s.Solids()) == 1, (name, s.isValid(), len(s.Solids()))
    parts.append((name, s, group, mat))


def shaft_y(x, y, z, r, h):
    return cyl(x, y, z, r, h, (0, 1, 0))


def screw_y(x, y, z, r, h):
    sh = shaft_y(x, y, z, r, h).fuse(shaft_y(x, y + h, z, r * 1.7, 1.35))
    return sh.cut(box(x - 0.30, x + 0.30, y + h + 0.8, y + h + 2, z - r * 2, z + r * 2))


def hemisphere(x, y, z, r):
    return cq.Solid.makeSphere(r, V(x, y, z), V(0, 0, 1), -90, 90)


def spring(x, y):
    pitch = (16.2 - 0.34) / 11.5
    helix = cq.Wire.makeHelix(pitch, 16.2 - 0.34, 1.5)
    wire = (
        cq.Workplane("XZ").center(1.5, 0).circle(0.17).sweep(helix, isFrenet=True).val()
    )
    return wire.translate((x, y, 14.97))


def which(side, word):
    return ("I " if side == -1 else "O ") + word


def factory():
    aperture = box(-12.8, 12.8, -4.65, 4.65, -1, 4)
    put(
        "Reference bezel 33 x 15",
        box(-16.5, 16.5, -7.5, 7.5, 0.02, 2).cut(aperture),
        mat="dark",
    )
    # Retain the active skin of the digitised section. The internal snap mechanism is OEM.
    pts = SECTION[::2]
    shape = plate([*pts, (pts[-1, 0], 0.5), (pts[0, 0], 0.5)], -4.0, 8.0)
    put("Reference rocker, OFF contour", shape, "rocker", "dark")
    # A continuous strip stays under both stationary sight lines as the curved face rotates.
    xs = np.linspace(-7.55, 11.60, 251)
    outline = [(x, surface(-1, x) + 0.012) for x in xs]
    cap = plate(outline + [(x, z + 0.05) for x, z in reversed(outline)], 1.05, 2.65)
    put("Removable matte reflectance stripe", cap, "rocker", "ivory")


def drive():
    # Positive C-jaw frame bears on the upper deck and lower shell; no under-bench projection.
    f = None
    for s in (-1, 1):
        x = -21 if s < 0 else 26
        lower = box(x - 4, x + 4, -23.55, -21.25, -17.0, 9)
        spine = box(x - 4, x + 4, -23.55, 17.9, 4.5, 9)
        top = box(x - 4, x + 4, 15.0, 17.9, -13.4, 9)
        side = lower.fuse(spine, top).cut(shaft_y(x, 14.8, -11.0, 1.37, 3.4))
        shelf = box(x - 2.5, x + 2.5, 10, 15.8, 7.0, 48)
        side = side.fuse(shelf)
        f = side if f is None else f.fuse(side)
        put(
            which(s, "lower jaw shoe"),
            box(x - 3.7, x + 3.7, -21.25, -20.50, -16.9, -11),
            "fixed",
            "pad",
        )
        put(
            which(s, "clamp swivel pad"),
            box(x - 3.75, x + 3.75, 12.50, 14.35, -13.10, -8.90),
            "fixed",
            "pad",
        )
        put(
            which(s, "M3 padded jaw screw"),
            screw_y(x, 14.35, -11.0, 1.49, 4.5),
            mat="metal",
        )
    frame = f.fuse(box(-22, 27, 11.6, 15.8, 45.8, 49.2))
    # Guide bridge and fixed reflectance head bridge attach between the two spines.
    frame = frame.fuse(box(-22, 27, 11.65, 15.8, 24, 28))
    frame = frame.fuse(
        box(-20, -16, -4.5, 13.0, 24, 29.7), box(16, 20, -4.5, 13.0, 24, 29.7)
    )
    guide = box(-19, 19, -4.8, 0.75, 24.0, 29.7)
    for s in (-1, 1):
        guide = guide.cut(cyl(s * PAD_X, -1.85, 23.8, 2.38, 6.2))
    frame = frame.fuse(guide)
    # Servo underside tabs are supported at y=9.5; no load is carried by its plastic shaft lead.
    for x in (-7.85, 19.15):
        ear = box(x - 1.7, x + 1.7, 9.5, 12.95, 39.8, 48)
        frame = frame.fuse(ear).cut(shaft_y(x, 9.0, HORN_H, 1.03, 5.0))
        put(
            ("Left" if x < 0 else "Right") + " servo M2 clamp bolt",
            screw_y(x, 6.55, HORN_H, 0.97, 6.55),
        )
    # Camera-side sensor bracket. Reader sits above the pusher plane.
    frame = frame.fuse(box(-22, 27, 5.3, 8.4, 7.0, 12.4))
    for x in (-11.4, 11.4):
        boss = box(x - 1.7, x + 1.7, 2, 6.0, 11.50, 14.1).cut(
            cyl(x, 3.7, 11.5, 0.64, 3.0)
        )
        frame = frame.fuse(boss)
        screw = cyl(x, 3.7, 10.20, 0.77, 3.2).fuse(cyl(x, 3.7, 9.80, 1.18, 0.4))
        frame = frame.cut(cyl(x, 3.7, 10.15, 0.81, 4.2))
        put(("Left" if x < 0 else "Right") + " sensor board screw", screw)
    # Third head witnesses the physical horn at neutral; tucked behind its swept plane.
    frame = frame.fuse(
        box(15.8, 19.0, -13.1, -4.0, 25.0, 28),
        box(16.0, 18.5, -13.1, -10.2, 25.2, 44.0),
        box(8.25, 18.0, -13.1, -11.8, 40.35, 43.60),
    )
    put("Releasable two-jaw bridge with guide", frame)
    put("Park optical carrier", box(8.3, 14.1, -11.8, -10.5, 40.35, 43.60), mat="green")
    put("Park VCNT2020", box(8.8, 11.3, -10.5, -9.7, 41.0, 43.0), mat="dark")
    sensor = box(-13.4, 13.4, 1.05, 5.15, 10.90, 11.50)
    for x in (-11.4, 11.4):
        sensor = sensor.cut(cyl(x, 3.7, 10.5, 0.85, 2.0))
    put("Dual chopped reflectance flex stiffener", sensor, mat="green")
    for s in (-1, 1):
        x = s * SENSOR_X
        put(
            which(s, "VCNT2020 window"),
            box(x - 1.25, x + 1.25, 1.6, 3.6, 10.10, 10.90),
            mat="dark",
        )
    # Servo footprint and slotted mounting ears match drawing; envelope includes shaft stack.
    body = box(-5.95, 17.25, 4.6, 23.5, HORN_H - 6.25, HORN_H + 6.25)
    for x in (-7.85, 19.15):
        wing = box(x - 2.8, x + 2.8, 7.1, 9.5, HORN_H - 5.9, HORN_H + 5.9)
        wing = wing.cut(shaft_y(x, 7, HORN_H, 1.08, 2.8))
        body = body.fuse(wing)
    body = body.fuse(shaft_y(0, 1.6, HORN_H, 5.7, 4))
    put("FEETECH FS90 case and ears", body, mat="blue")

    def spline(y, h, clearance):
        # Catalogue controls 20T / OD4.8; the real matched FS90 horn supplies the proprietary flanks.
        radii = np.tile([2.16, 2.40, 2.40, 2.16], 20) + clearance
        phase = np.arange(80) * 2 * math.pi / 80
        profile = list(zip(radii * np.cos(phase), HORN_H + radii * np.sin(phase)))
        return plate(profile, y, h)

    spindle = spline(-3.48, 5.08, 0).cut(shaft_y(0, -3.55, HORN_H, 0.79, 3.0))
    put("Factory 20T output envelope", spindle, "horn", "dark")
    flange = box(-7.45, 7.45, -5.35, -3.55, HORN_H - 1.95, HORN_H + 1.95)
    flange = flange.fuse(shaft_y(0, -3.55, HORN_H, 3.40, 4.45))
    flange = flange.cut(spline(-3.50, 4.45, 0.045), shaft_y(0, -5.5, HORN_H, 0.90, 2.2))
    arm = box(-13.6, 13.6, -7.50, -5.35, HORN_H - 1.55, HORN_H + 1.55)
    arm = arm.cut(shaft_y(0, -7.60, HORN_H, 0.95, 2.45))
    for s in (-1, 1):
        a = s * 5.0
        flange = flange.cut(shaft_y(a, -5.50, HORN_H, 0.76, 2.12))
        arm = arm.cut(
            shaft_y(a, -7.60, HORN_H, 0.58, 2.45),
            shaft_y(s * DRIVE_R, -7.6, HORN_H, 0.59, 2.4),
        )
        put(
            which(s, "horn flange M1.4 fixing"),
            screw_y(a, -7.40, HORN_H, 0.68, 3.85),
            "horn",
            "metal",
        )
        pin = shaft_y(s * DRIVE_R, -7.25, HORN_H, 0.68, 1.90).fuse(
            shaft_y(s * DRIVE_R, -5.35, HORN_H, 0.82, 5.50),
            shaft_y(s * DRIVE_R, 0.15, HORN_H, 1.28, 0.65),
        )
        pin = pin.cut(
            box(
                s * DRIVE_R - 0.18,
                s * DRIVE_R + 0.18,
                0.50,
                0.85,
                HORN_H - 1.4,
                HORN_H + 1.4,
            )
        )
        put(which(s, "removable shoulder pin"), pin, "horn", "metal")
    put("Matched stock 20T horn and bored ears", flange, "horn", "ivory")
    put("Twin eccentric extension arm", arm, "horn", "dark")
    put(
        "Horn park narrow reflective stripe",
        box(9.05, 11.05, -7.55, -7.5, 41.7, 42.3),
        "horn",
        "ivory",
    )
    screw = shaft_y(0, -8.05, HORN_H, 1.50, 0.55).fuse(
        shaft_y(0, -7.50, HORN_H, 0.8, 6.0)
    )
    put("Axial horn screw", screw, "horn")
    for s in (-1, 1):
        x = PAD_X * s
        y = -1.85
        tube = ring(x, y, 13.25, 2.22, 0.97, 1.1).fuse(
            ring(x, y, 14.35, 2.22, 1.86, 16.65), cyl(x, y, 31.0, 2.22, 8.5)
        )
        lo, hi = sorted((x, s * 13.65))
        rh = box(lo - 1.0, hi + 1.0, -3.75, -0.12, 38.6, 44.25)
        u, v = sorted((s * 7.7, s * 12.25))
        slot = box(u, v, -4.1, 0.1, HORN_H - 0.96, HORN_H + 0.96)
        for xx in (u, v):
            slot = slot.fuse(shaft_y(xx, -4.1, HORN_H, 0.96, 4.5))
        tube = tube.fuse(rh.cut(slot))
        put(
            which(s, "captured slotted spring barrel"),
            tube,
            which(s, "barrel"),
            "brass",
        )
        tip = hemisphere(x, y, PARK_TIP + TIP_R, TIP_R).fuse(
            cyl(x, y, PARK_TIP + TIP_R, 0.86, 3.30), cyl(x, y, 14.34, 1.66, 0.46)
        )
        put(
            which(s, "rounded pusher and captive piston"), tip, which(s, "tip"), "ivory"
        )
        put(which(s, "compression spring"), spring(x, y), which(s, "spring"), "metal")


def main():
    factory()
    drive()
    assembly = cq.Assembly(name="Conditional external rocker")
    rows = []
    data = {}
    for i, (name, shape, group, mat) in enumerate(parts):
        # Map x,y,z to world x,z,-y, by a +90 degree rotation about world X.
        geom = shape.rotate((0, 0, 0), (1, 0, 0), 90).translate(tuple(ORIGIN))
        assembly.add(geom, name=name, color=cq.Color(*COLORS[mat]))
        verts, faces = shape.tessellate(0.026, 0.13)
        data["v" + str(i)] = np.array([p.toTuple() for p in verts], np.float32)
        data["f" + str(i)] = np.array(faces, np.int32)
        rows.append(
            dict(name=name, group=group, color=COLORS[mat], volume_mm3=shape.Volume())
        )
    path = DEST / "Lamp-rocker-first-article.step"
    assembly.save(str(path))
    chk = cq.importers.importStep(str(path)).val().Solids()
    assert len(chk) == len(rows) and all(w.isValid() for w in chk)
    np.savez_compressed(DEST / "parts.npz", **data)
    (DEST / "parts.json").write_text(json.dumps(rows, indent=2) + "\n")
    print("reopened STEP", len(chk), "valid solids", flush=True)


if __name__ == "__main__":
    main()
