"""Generate the two cut-to-fit transmissions in millimetres from the commercial profiles."""

from pathlib import Path
import json
import math
import numpy as np
import cadquery as cq
from cadquery import Vector as V
from layout import Drive, AXES, profiles

P = Path(__file__).resolve().parent
OUT = P / "cad"
OUT.mkdir(exist_ok=True)
Z = np.array([0.0, 0.0, 1])
Y = np.array([0.0, 1.0, 0])


def vv(x):
    return V(*np.asarray(x, float).tolist())


def cyl(c, r, h, d=Z):
    return cq.Solid.makeCylinder(float(r), float(h), vv(c), vv(d))


def ring(c, ro, ri, h):
    return cyl(c, ro, h).cut(cyl(c, ri, h))


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def wire(points, z):
    arr = [V(float(x), float(y), z) for x, y in points]
    return cq.Wire.makePolygon(arr, close=True)


def plate(poly, z, h, holes=()):
    return cq.Solid.extrudeLinear(
        wire(poly, z), [wire(p, z) for p in holes], V(0, 0, h)
    )


def capsule(a, b, R, z, h):
    a = np.asarray(a)
    b = np.asarray(b)
    d = b - a
    if np.linalg.norm(d) < 1e-6:
        return cyl([*a, z], R, h)
    t = d / np.linalg.norm(d)
    n = np.array([-t[1], t[0]])
    return (
        plate((a + n * R, b + n * R, b - n * R, a - n * R), z, h)
        .fuse(cyl([*a, z], R, h), cyl([*b, z], R, h))
        .clean()
    )


def hexpr(c, af, h):
    a = np.arange(6) * math.tau / 6
    return plate(
        np.column_stack((np.cos(a), np.sin(a))) * af / math.sqrt(3) + c[:2], c[2], h
    )


def capscrew(c, d, length, hd, hh, af):
    c = np.array(c)
    o = cyl(c - [0, 0, length], d / 2, length).fuse(cyl(c, hd / 2, hh))
    return o.cut(hexpr(c + [0, 0, hh * 0.44], af, hh))


def rotate(s, deg, c):
    return s.rotate(vv(c), vv(np.array(c) + Z), deg)


parts = []


def put(n, s, group, mat):
    if not s.isValid() or len(s.Solids()) != 1:
        raise ValueError((n, s.isValid(), len(s.Solids())))
    parts.append((n, s, group, mat))


def bearing(prefix, c, r0, r1, h):
    c = np.asarray(c)
    # Simplified shields/races, with a real clearance through the bore.
    w = (r1 - r0) * 0.43
    put(prefix + " inner race", ring(c, r0 + w, r0, h), "bearing", "steel")
    put(
        prefix + " shielded outer race",
        ring(c, r1, r0 + w + 0.08, h),
        "bearing",
        "steel",
    )


def stage(g):
    ax = g.axis
    z = g.z
    knob_center = g.o
    drive_center = g.d

    def emit(n, s, group="fixed", mat="aluminium"):
        put(ax + " " + n, s, group, mat)

    out, inside, orig, remote = profiles(g)
    origin = g.world(orig)
    rem = g.world(remote)
    emit(
        "4 mm toothed belt",
        plate(g.world(out), z - 2, 4, [g.world(inside)]),
        "belt",
        "urethane",
    )
    # Slotted commercial ring with a turned clamping neck; separate split collar squeezes it.
    bore = g.knob_od / 2 + 0.14
    neck = (22.55 if ax == "AX03" else 20.90) / 2
    tooth = plate(origin, z - 2.4, 4.8)
    sleeve = tooth.fuse(cyl([*knob_center, z + 2.4], neck, 5.1)).cut(
        cyl([*knob_center, z - 2.42], bore, 10.0)
    )
    # Register the saw at a valley. Only the slit can interrupt the circle.
    slot = box(
        knob_center[0] - 0.17,
        knob_center[0] + 0.17,
        knob_center[1],
        knob_center[1] + 17,
        z - 2.6,
        z + 7.8,
    )
    slit_angle = math.degrees(math.atan2(g.e[1], g.e[0]) + g.side * (-math.pi / 2)) - 90
    sleeve = sleeve.cut(rotate(slot, slit_angle, [*knob_center, z])).clean()
    emit("slit piloted knob pulley", sleeve, "knob", "aluminium")
    # Removable sacrificial C-shaped film at the knob bore. Bore is a survey parameter.
    liner = (
        ring([*knob_center, z - 2.2], bore - 0.01, g.knob_od / 2, 9.5)
        .cut(rotate(slot, slit_angle, [*knob_center, z]))
        .clean()
    )
    emit("split protective knob liner", liner, "knob", "polymer")
    R = 14.1 if ax == "AX03" else 13.2
    sx = neck + 0.90
    c = ring([*knob_center, z + 2.65], R, neck, 4.6)
    for sign in [-1, 1]:
        x = knob_center[0] + sign * sx
        c = c.cut(cyl([x, knob_center[1] - 10, z + 4.95], 0.625, 10, Y))
        c = c.cut(cyl([x, knob_center[1], z + 4.95], 0.88, 12, Y))
        c = c.cut(cyl([x, knob_center[1] + 2.55, z + 4.95], 1.52, 12, Y))
        # Positive head to negative tapped half; 5.8 mm length gives 3.25 mm nominal engagement.
        screw = capscrew([0, 0, 0], 1.6, 5.8, 2.8, 1.55, 1.5)
        screw = screw.rotate(V(0, 0, 0), V(1, 0, 0), -90).translate(
            V(x, knob_center[1] + 2.55, z + 4.95)
        )
        emit("cross clamp screw " + str(sign), screw, "knob", "steel")
    for side, y0, y1 in (("A", -16, -0.13), ("B", 0.13, 16)):
        emit(
            "two-piece clamp " + side,
            c.intersect(
                box(
                    knob_center[0] - 20,
                    knob_center[0] + 20,
                    knob_center[1] + y0,
                    knob_center[1] + y1,
                    z,
                    z + 10,
                )
            ).clean(),
            "knob",
        )
    # One turned remote rotor with the driven tooth section and Ø16 cuff interface.
    rotor = plate(rem, z - 2.4, 4.8).fuse(
        cyl([*drive_center, z - 19], 8, 16.6), cyl([*drive_center, z + 2.4], 3, 9.32)
    )
    flange_r = g.r + 1.35
    for direction in (-1, 1):
        fz = z + 2.4 if direction == 1 else z - 3.0
        flange = ring(
            [*drive_center, fz], flange_r, 3.07 if direction == 1 else 8.06, 0.6
        )
        for k in range(3):
            angle = (k * 120 + (60 if direction < 0 else 0)) * math.pi / 180
            xy = drive_center + 9.35 * np.array([math.cos(angle), math.sin(angle)])
            flange = flange.cut(cyl([*xy, fz - 0.1], 0.89, 0.8))
            rotor = rotor.cut(
                cyl([*xy, z + 0.52 if direction > 0 else z - 2.5], 0.625, 1.99)
            )
            screw = capscrew([0, 0, 0], 1.6, 2.5, 2.8, 1.05, 1.3)
            if direction < 0:
                screw = screw.rotate(V(0, 0, 0), V(1, 0, 0), 180)
            screw = screw.translate(V(*xy, z + direction * 3.0))
            emit(
                "flange " + str(direction) + " screw " + str(k + 1),
                screw,
                "remote",
                "steel",
            )
        emit("guide flange " + str(direction), flange, "remote", "steel")
    rotor = rotor.cut(cyl([*drive_center, z + 8.4], 1.025, 4.15)).clean()
    emit("integral cup arbor and pulley", rotor, "remote", "aluminium")
    # Ø6 shaft: two 6×10×3 MR106 bearings, lower inner spacer, outer shoulder and screw-on outer retainer.
    emit(
        "inner shoulder spacer",
        ring([*drive_center, z + 3], 4.15, 3.015, 2.8),
        "remote",
        "steel",
    )
    for idx, level in enumerate((5.8, 8.8)):
        bearing(
            ax + " spindle bearing " + str(idx + 1), [*drive_center, z + level], 3, 5, 3
        )
    # Spindle is shouldered at both ends via bottom spacer and top clamp washer.
    emit(
        "shaft retaining washer",
        ring([*drive_center, z + 11.8], 4.0, 1.35, 0.6),
        "remote",
        "steel",
    )
    emit(
        "shaft retainer M2.5",
        capscrew([*drive_center, z + 12.4], 2.5, 3.8, 4.6, 1.5, 2),
        "remote",
        "steel",
    )
    # A real reversible stage edge clamp, with the new plate clear of both stacked controls.
    cy = -77.5 if ax == "AX03" else -7.0
    # Z144/155 are nominal lower/upper faces of the incumbent machined stage plate.
    post_xy = np.array([83.4, cy])
    Id = g.idler
    y0 = g.y - 2.0
    y1 = g.r + g.ri + 0.65
    sl0 = g.world([g.C / 2, y0])
    sl1 = g.world([g.C / 2, y1])
    z0 = z + 4.9
    z1 = z + 11.8
    bracket = capsule(drive_center, post_xy, 6.25, z0, z1 - z0).fuse(
        capsule(drive_center, sl0, 5, z0, z1 - z0),
        capsule(sl0, sl1, 4.75, z0, z1 - z0),
        cyl([*drive_center, z0], 8.2, z1 - z0),
    )
    idler_seat = z + 8.9 if ax == "AX04" else z1
    if ax == "AX04":
        bracket = bracket.cut(
            capsule(sl0, sl1, 5.65, idler_seat, z1 - idler_seat + 0.1)
        )
    bracket = bracket.cut(capsule(sl0, sl1, 2.17, z0 - 0.1, z1 - z0 + 0.2))
    bracket = bracket.cut(
        cyl([*drive_center, z0 - 0.1], 4.25, z1 - z0 + 0.2),
        cyl([*drive_center, z + 5.8], 5.005, 6.1),
    )
    jaw = box(78.55, 88.25, cy - 6, cy + 6, z0, 159.8).fuse(
        box(70, 88.25, cy - 6, cy + 6, 140.3, 143.65),
        box(69.7, 88.25, cy - 6, cy + 6, 156.8, 160.2),
    )
    # Captive round swivel shown as soft disc and metal threaded pad screw. Drill only retrofit body.
    for j, yy in enumerate([cy - 3.40, cy + 3.40]):
        jaw = jaw.cut(cyl([73, yy, 156.75], 1.25, 3.6))
        emit(
            "stage clamp pad " + str(j + 1),
            cyl([73, yy, 155], 2.35, 0.66),
            "fixed",
            "polymer",
        )
        emit(
            "stage clamp screw " + str(j + 1),
            capscrew([73, yy, 161.55], 3, 5.9, 5.1, 2.7, 2.5),
            "fixed",
            "steel",
        )
    bracket = bracket.fuse(jaw).clean()
    for sign in (-1, 1):
        xy = drive_center + [0, sign * 6.65]
        bracket = bracket.cut(cyl([*xy, z + 8.9], 0.625, 3.1))
    emit("reaction jaw and slotted bearing bridge", bracket.clean())
    emit(
        "understage protective pad",
        box(70.2, 77.5, cy - 5.7, cy + 5.7, 143.65, 144),
        "fixed",
        "polymer",
    )
    cap = ring([*drive_center, z + 11.8], 8.0, 4.55, 0.65)
    for k in (-1, 1):
        xy = drive_center + [0, k * 6.65]
        cap = cap.cut(cyl([*xy, z + 11.75], 0.87, 0.8))
        emit(
            "bearing cap screw " + str(k),
            capscrew([*xy, z + 12.45], 1.6, 3.3, 2.8, 1.25, 1.3),
            "fixed",
            "steel",
        )
    emit("outer race retaining plate", cap, "fixed", "steel")
    bearing(ax + " backside 626-2Z", [*Id, z - 3], 3, 9.5, 6)
    stud = cyl([*Id, z - 4.7], 4.45, 1.7).fuse(
        cyl([*Id, z - 3], 3, 6), cyl([*Id, z + 3], 2, idler_seat + 4.2 - (z + 3))
    )
    stud = stud.cut(hexpr(np.array([*Id, z - 4.8]), 2.5, 1.3))
    emit("idler shoulder stud", stud, "fixed", "steel")
    emit("idler shoulder spacer", ring([*Id, z + 3], 4.35, 2.05, 1.9), "fixed", "steel")
    emit(
        "idler locking washer",
        ring([*Id, idler_seat], 4.4, 2.12, 0.8),
        "fixed",
        "steel",
    )
    hn = hexpr(np.array([*Id, idler_seat + 0.8]), 7, 3.2).cut(
        cyl([*Id, idler_seat + 0.7], 1.65, 3.5)
    )
    emit("idler clamp nut M4", hn, "fixed", "steel")


def main():
    for name in AXES:
        stage(Drive(name))
    assembly = cq.Assembly(name="AX03-AX04-stage-first-article")
    colors = {
        "aluminium": (0.42, 0.46, 0.49),
        "steel": (0.73, 0.73, 0.69),
        "urethane": (0.21, 0.34, 0.32),
        "polymer": (0.12, 0.19, 0.19),
    }
    data = {}
    rows = []
    for i, (name, shape, group, mat) in enumerate(parts):
        assembly.add(shape, name=name, color=cq.Color(*colors[mat]))
        verts, faces = shape.tessellate(0.026, 0.14)
        data[f"v{i}"] = np.array([p.toTuple() for p in verts], np.float32)
        data[f"f{i}"] = np.array(faces, np.int32)
        rows.append(
            dict(
                name=name,
                group=group,
                material=mat,
                volume_mm3=round(shape.Volume(), 4),
            )
        )
    assembly.save(str(OUT / "Stage-drive-first-article.step"))
    np.savez_compressed(OUT / "assembly.npz", **data)
    (OUT / "parts.json").write_text(json.dumps(rows, indent=2) + "\n")
    print("Exported", len(rows), "valid solids")


if __name__ == "__main__":
    main()
