"""Positive dock, fixed edge clamp, receiver, matched jaw leaves and push-heel CAD."""

from pathlib import Path
import math, json
import numpy as np, cadquery as cq
from geometry import *

P = Path(__file__).resolve().parent
T = P / "cad"
T.mkdir(exist_ok=True)
V = cq.Vector


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, V(x, y, z))


def cyl(x, y, z, r, h, d=(0, 0, 1)):
    return cq.Solid.makeCylinder(r, h, V(x, y, z), V(*d))


def cone(x, y, z, r1, r2, h):
    return cq.Solid.makeCone(r1, r2, h, V(x, y, z))


def union(*parts):
    p = parts[0]
    for s in parts[1:]:
        p = p.fuse(s)
    return p.clean()


def poly(points, z, h):
    return cq.Workplane("XY", origin=(0, 0, z)).polyline(points).close().extrude(h).val()


def hole(s, x, y, z, r, l, d=(0, 0, 1)):
    return s.cut(cyl(x, y, z, r, l, d))


def prism_perp(p, q, width, z, h):
    p, q = np.array(p), np.array(q)
    x = q - p
    x = x / np.linalg.norm(x)
    n = np.array([-x[1], x[0]]) * width / 2
    return poly([tuple(p + n), tuple(q + n), tuple(q - n), tuple(p - n)], z, h)


def fast(x, y, z, d, h, stem):
    return union(cyl(x, y, z, d / 2, h), cyl(x, y, z + h, 0.82 * d, stem))


def parts():
    parts = {}

    def add(n, group, mat, s):
        assert s.isValid() and len(s.Solids()) == 1, (n, s.isValid(), len(s.Solids()))
        parts[n] = (group, mat, s)

    X, Y = PIN_X, PIN_Y
    rx, ry = BUSH
    # Source stage plate ends at X=-78 and Z144..155. Opposed removable pads
    # and threaded lower screws carry the stationary actuator. No hole in stand.
    c = union(
        box(-108, 10, 140.0, 33.4, 19.4, 3.4),
        box(-84, 10, 141.2, 5.9, 19.4, 15.1),
        box(-81.3, 10, 155.20, 11.1, 19.4, 2.1),
        box(-110.5, 10, 140, 4, 19.4, 37.5),
        box(-109.0, 10, 172.9, 24.2, 19.4, 4.6),
    )
    # Two broad, independently preloaded shoes on each face. Wall X=-78.10
    # leaves a small installation allowance, with bonded phenolic key strips.
    c = union(c, box(-78.4, 10, 140, 7.7, 19.4, 3.4))
    for y in (13.8, 25.6):
        c = hole(c, -74.2, y, 139.5, 1.52, 5)
    # A separate guide below the plunging proof bar retains the locating pin
    # in a complete ring throughout its working stroke.
    c = union(c, cyl(X, Y, 164.55, 3.8, 7.2), box(-106.7, Y - 1.6, 168.3, 18.2, 3.2, 3.25))
    c = hole(c, X, Y, 164.3, 2.025, 14)
    # Upper bearing block for the parallel lead screw on X-8.
    SX = X - 8.0
    c = hole(c, SX, Y, 171.8, 1.36, 6.0)
    # Crossbar and spring travel clear all of the earlier top roof, which ends
    # at 177.5 mm. Two deep open clearance ports admit the free probe sleeves.
    for dy in (-6.2, 6.2):
        c = hole(c, X, Y + dy, 167, 1.55, 15)
    c = c.cut(box(X - 2.55, Y - 8.55, 171.81, 5.1, 17.1, 6.3))
    c = c.cut(box(X - 1.40, Y + 8.04, 171.81, 2.8, 4.54, 6.3))
    c = c.cut(cyl(X, Y, 171.75, 3.20, 6.05))
    for k, y in enumerate((13.8, 25.6), 1):
        add(
            f"FD02 top clamp pad {k}",
            "stationary",
            "pad",
            box(-77.4, y - 2.25, 155, 6.8, 4.5, 0.20),
        )
        add(
            f"FD02 underside clamp shoe {k}",
            "stationary",
            "bronze",
            cyl(-74.2, y, 143.43, 2.45, 0.57),
        )
        add(
            f"FD02 M3 adjustable clamp screw {k}",
            "stationary",
            "steel",
            union(cyl(-74.2, y, 138.22, 1.48, 5.30), cyl(-74.2, y, 136.7, 2.45, 1.52)),
        )
    add("FD01 edge frame and guide", "stationary", "frame", c)
    yoke = box(SX - 7.9, Y - 7.2, 200.0, 15.8, 14.4, 2.1)
    yoke = hole(yoke, SX, Y, 199.9, 2.45, 2.4)
    for sx, sy in ((-6.7, -5.6), (-6.7, 5.6), (4.4, 5.6)):
        yoke = union(yoke, cyl(SX + sx, Y + sy, 177.42, 1.13, 22.60))
    for sx in (-4.5, 4.5):
        yoke = hole(yoke, SX + sx, Y, 199.8, 0.85, 2.5)
    add("FD03 drive stand", "stationary", "frame", yoke)
    motor = box(SX - 6, Y - 5, 202.10, 12, 10, 25)
    for sx in (-4.5, 4.5):
        motor = hole(motor, SX + sx, Y, 202.0, 0.82, 2.0)
        add(
            f"FD03 M1.6 nose bolt {sx}",
            "stationary",
            "steel",
            union(cyl(SX + sx, Y, 200.15, 0.78, 3.3), cyl(SX + sx, Y, 199.2, 1.30, 0.96)),
        )
    add("FD04 Pololu 2367 gearmotor envelope", "stationary", "motor", motor)
    shaft = cyl(SX, Y, 193.10, 1.50, 9).cut(box(SX + 1.00, Y - 2, 192.9, 2, 4, 9.1))
    add("FD04 motor D output", "stationary", "steel", shaft)
    coupling = union(cyl(SX, Y, 193.05, 2.65, 4.85), cyl(SX, Y, 171.90, 1.24, 21.16))
    bore = cyl(SX, Y, 193.075, 1.52, 5.0).cut(box(SX + 1.02, Y - 2, 193, 2, 4, 5))
    coupling = union(coupling, cyl(SX, Y, 177.57, 2.12, 0.51))
    coupling = coupling.cut(cyl(SX, Y, 172.32, 1.28, 0.53).cut(cyl(SX, Y, 172.30, 1.155, 0.57)))
    add("FD05 retained fine lead and D socket", "stationary", "steel", coupling.cut(bore))
    washer = (
        cyl(SX, Y, 172.32, 2.07, 0.53)
        .cut(cyl(SX, Y, 172.3, 1.18, 0.62))
        .cut(box(SX, Y - 0.18, 172.2, 2.25, 0.36, 0.8))
    )
    add("FD05 retained thrust snap ring", "stationary", "steel", washer)
    # The moving carriage is positively prevented from turning by the ground
    # plunger tail in its second hole and the fixed side column.
    pz = UP_TIP
    zt = pz + 23.70
    drive = union(box(SX - 2.25, Y - 2.25, zt, 10.50, 4.50, 2.50), cyl(X, Y, zt, 2.25, 2.50))
    drive = hole(hole(drive, SX, Y, zt - 0.2, 1.25, 3), X, Y, zt - 0.2, 0.86, 3)
    add("FD12 bronze fine-thread travelling crossbar", "driver", "bronze", drive)
    pin = union(
        cone(X, Y, pz, 0.42, 1.998, 1.5),
        cyl(X, Y, pz + 1.5, 1.998, 13.70),
        cyl(X, Y, pz + 13.82, 2.55, 0.18),
        cyl(X, Y, pz + 15.15, 0.80, 11.10),
        cyl(X, Y, pz + 26.20, 1.40, 0.60),
    )
    add("FD06 ground plunger and retained pickup tail", "traveler", "steel", pin)
    wing = union(
        cyl(X, Y, pz + 14.0, 3.13, 1.2), box(X - 1.95, Y - 8.15, pz + 14.0, 3.90, 16.3, 1.2)
    )
    wing = hole(wing, X, Y, pz + 13.9, 2.00, 1.6)
    for iy in (-6.2, 6.2):
        wing = hole(wing, X, Y + iy, pz + 13.9, 1.10, 1.6)
    add("FD07 clamped proof-contact crosshead", "traveler", "shuttle", wing)
    # A separate keyed follower prevents the probe wing rotating about the
    # plunger's round shank. It remains >5 mm inside its fixed eye at full lock.
    gy = Y - 4.10
    add(
        "FD07 ground antirotation follower", "traveler", "steel", cyl(X, gy, pz + 14.0, 0.71, 18.75)
    )
    bracket = union(
        box(SX - 6.7, gy - 0.9, 184.40, 14.7, 1.8, 1.75), cyl(X, gy, 184.40, 1.55, 1.75)
    )
    bracket = hole(bracket, X, gy, 184.2, 0.76, 2.30)
    add("FD07 fixed follower guide on motor stand", "stationary", "frame", bracket)
    # The matched Ø4 collar on the ground stem carries the bolted split wing;
    # keep the shoulder material outside the load-bearing lower guide.
    add(
        "FD07 retaining ring over probe block",
        "traveler",
        "steel",
        cyl(X, Y, pz + 15.20, 2.35, 0.42).cut(cyl(X, Y, pz + 15.10, 0.81, 0.61)),
    )

    def helix(z, h):
        w = cq.Wire.makeHelix(h / 8.0, h, 1.25).translate((X, Y, z))
        return (
            cq.Workplane("XZ", origin=(X + 1.25, Y, z)).circle(0.125).sweep(w, isFrenet=True).val()
        )

    add("FD13 stalled-approach cushion spring", "traveler", "steel", helix(pz + 15.75, 7.825))
    for j, off in enumerate((-6.2, 6.2), 1):
        # Exact 0906-1: 4.50 from free tip to seating face, 1.75 tail,
        # 1.07 moving tip, 1.50/1.63 body, 1.83 flange and .43 tail.
        sleeve = union(cyl(X, Y + off, 172.95, 1.08, 8.60), cyl(X, Y + off, 180.05, 1.25, 0.30))
        sleeve = hole(hole(sleeve, X, Y + off, 172.90, 0.95, 2.80), X, Y + off, 175.66, 0.31, 6.0)
        add(f"FD08 insulated probe socket {j}", "traveler", "poly", sleeve)
        nut = cyl(X, Y + off, 181.55, 1.25, 0.49).cut(cyl(X, Y + off, 181.51, 0.31, 0.65))
        add(f"FD08 insulated sleeve retainer {j}", "traveler", "poly", nut)
        barrel = union(
            cyl(X, Y + off, 173.01, 0.75, 1.99),
            cyl(X, Y + off, 174.99, 0.815, 0.31),
            cyl(X, Y + off, 175.29, 0.915, 0.41),
            cyl(X, Y + off, 175.70, 0.215, 1.75),
        )
        barrel = hole(barrel, X, Y + off, 172.97, 0.545, 1.52)
        add(f"FD08 Mill-Max barrel {j}", "traveler", "bronze", barrel)
        tip = union(
            cq.Solid.makeSphere(0.535, V(X, Y + off, 171.735), V(0, 0, 1), -90, 90),
            cyl(X, Y + off, 171.735, 0.535, 1.40),
        )
        add(f"FD08 spring tip {j}", "contact", "gold", tip)
    # NC/NO return switch is fixed. A simple insulated leaf on the actual pin
    # wing, not the lead nut, depresses the upside-down plunger only at UP.
    sw = box(X - 2.9, Y + 8.8, 182.80, 5.8, 12.8, 6.5)
    for q in (2.1, 8.6):
        sw = hole(sw, X - 3.1, Y + 8.8 + q, 185.5, 1.0, 6.3, (1, 0, 0))
    add("FD14 Omron D2F-01F return switch", "stationary", "chip", sw)
    arm = box(X - 1.15, Y + 7.45, pz + 14.0, 2.30, 4.63, 1.2)
    add("FD14 return witness contact toe", "traveler", "shuttle", arm)
    add("FD14 plunger operating tip", "stationary", "poly", cyl(X, Y + 11.2, 181.55, 0.65, 1.3))
    switchbr = union(
        box(X - 5.75, Y + 7.8, 175.48, 2.80, 14.8, 13.82),
        box(X - 9.6, Y + 6.7, 175.48, 6.1, 3.5, 2.0),
    )
    for q in (2.1, 8.6):
        switchbr = hole(switchbr, X - 6.0, Y + 8.8 + q, 185.5, 0.85, 3.5, (1, 0, 0))
        add(
            f"FD14 M1.6 switch fastener {q}",
            "stationary",
            "steel",
            cyl(X - 5.65, Y + 8.8 + q, 185.5, 0.8, 8.80, (1, 0, 0)),
        )
    add("FD14 switch mounting flange", "stationary", "frame", switchbr)
    # Receiver is attached to the left end of the translating OEM X/Y rail.
    # Wide planar arm carries the displacement load. The clevis has an end
    # stop, two lips and a removable exterior pressure jaw with four M2 seats.
    R = union(
        cyl(rx, ry, RECEIVER_BOTTOM, 8.2, 4.75),
        prism_perp((rx + 1.4, ry), (-25.0, -2.20), 19.5, 159.4, 3.8),
        box(-29.0, -5.78, 157.8, 25.0, 5.03, 5.4),
        box(-29.0, -5.78, 156.2, 25.0, 0.68, 2.2),
        box(-29.0, -5.78, 156.0, 25.0, 5.03, 0.46),
        box(-29, -5.78, 156.4, 1.35, 5.03, 2.2),
    )
    R = hole(R, rx, ry, 158.55, 3.04, 5.5)
    R = R.cut(box(-27.54, -5.05, 156.49, 24, 4.12, 1.17))
    R = R.cut(box(-26, -4.84, 157.67, 21.0, 3.75, 0.48))
    upper = box(-25.8, -4.78, 157.674, 20.65, 3.57, 0.34)
    for j in range(11):
        xx = -24 + j * 2.1
        upper = upper.cut(box(xx - 0.26, -4.72, 157.64, 0.52, 3.56, 0.21))
    add("FD09 nonmarking rail thrust strip", "receiver", "pad", upper)
    add(
        "FD09 lower fitted shim", "receiver", "steel", box(-25.5, -4.74, 156.46, 20.50, 3.62, 0.065)
    )
    for xx in (-24, -15, -7):
        R = hole(R, xx, -3.0, 157.3, 0.82, 6.4)
        add(
            f"FD09 M1.6 rail thrust screw {xx}",
            "receiver",
            "steel",
            cyl(xx, -3.0, 158.014, 0.79, 5.38),
        )
    traces = [
        prism_perp((rx, ry + sg * 6.2), (rx + 5.04, ry + sg * 0.48), 1.40, 163.05, 0.5)
        for sg in (-1, 1)
    ]
    pcb = union(
        *traces,
        *[cyl(rx, ry + sg * 6.2, 163.05, 1.50, 0.5) for sg in (-1, 1)],
        box(rx + 4.45, ry - 0.85, 163.05, 1.30, 1.7, 0.5),
    )
    recess = union(
        *[
            prism_perp((rx, ry + sg * 6.2), (rx + 5.04, ry + sg * 0.48), 1.6, 163.0, 0.65)
            for sg in (-1, 1)
        ],
        *[cyl(rx, ry + sg * 6.2, 163.0, 1.60, 0.65) for sg in (-1, 1)],
        box(rx + 4.35, ry - 0.95, 163.0, 1.5, 1.9, 0.65),
    )
    R = R.cut(recess)
    add("FD11 isolated resistive-witness substrate", "receiver", "poly", pcb)
    add("FD09 load-spreading XY receiver clevis", "receiver", "frame", R)
    bush = cyl(rx, ry, RECEIVER_BOTTOM, 3.0, 4.95).cut(cyl(rx, ry, 158.5, 2.015, 5.55))
    bush = bush.cut(cone(rx, ry, 162.55, 2.015, 3.02, 1.2))
    add("FD10 matched hardened lead-in bushing", "receiver", "steel", bush)
    for j, sy in enumerate((-6.2, 6.2), 1):
        add(
            f"FD11 isolated target land {j}",
            "receiver",
            "gold",
            cyl(rx, ry + sy, 163.55, 1.05, 0.20),
        )
    # The two insulated rail lands join only through a measured coded resistor.
    for j, sig in enumerate((-1, 1), 1):
        add(
            f"FD11 printed trace {j}",
            "receiver",
            "copper",
            prism_perp(
                (rx + 0.55, ry + sig * 6.2), (rx + 4.95, ry + sig * 0.50), 0.24, 163.55, 0.05
            ),
        )
    add(
        "FD11 coded 2k2 resistor",
        "receiver",
        "chip",
        box(rx + 4.55, ry - 0.80, 163.56, 0.80, 1.6, 0.45),
    )
    return parts


def build():
    out = parts()
    m = {}
    rows = {}
    for k, (g, mat, s) in out.items():
        vs, fs = s.tessellate(0.015, 0.12)
        i = f"P{len(rows) + 1:02}"
        m[i + "v"] = np.array([v.toTuple() for v in vs])
        m[i + "f"] = np.asarray(fs)
        rows[i] = {"name": k, "group": g, "material": mat, "volume_mm3": s.Volume()}
        if k.startswith(
            (
                "FD01 ",
                "FD03 drive",
                "FD05 ",
                "FD06 ",
                "FD07 ",
                "FD09 load",
                "FD10 ",
                "FD12 ",
                "FD14 switch mounting",
            )
        ):
            cq.exporters.export(s, str(T / (i + "-" + k.replace(" ", "-") + ".step")))
    np.savez_compressed(T / "dock.npz", **m)
    (T / "docks.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    build()
