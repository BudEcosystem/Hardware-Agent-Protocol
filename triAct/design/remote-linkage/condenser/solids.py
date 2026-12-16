"""Millimetre B-reps. Run with CadQuery 2.6 or later."""

from pathlib import Path
import math
import cadquery as cq

HERE = Path(__file__).resolve().parent
CAD = HERE / "cad"


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0))


def cylinder(radius, length, start, direction=(0, 0, 1)):
    return cq.Solid.makeCylinder(
        radius, length, cq.Vector(*start), cq.Vector(*direction)
    )


def yz_profile(x0, x1, points):
    return (
        cq.Workplane("YZ", origin=(x0, 0, 0))
        .polyline(points)
        .close()
        .extrude(x1 - x0)
        .val()
    )


def hex_tool(x, y, z, af, depth):
    return (
        cq.Workplane("XY", origin=(x, y, z))
        .polygon(6, 2 * af / math.sqrt(3))
        .extrude(depth)
        .val()
    )


def fork():
    # Open slot seats the five original M4 parts. The integral saddle bears
    # against the true cylindrical land; the casing gets two clearance holes.
    foot = box(-8.7, 8.7, -36.1, -24, 1, 6)
    slot = box(-3.8, 3.8, -34.0, -23, 0, 7)
    foot = foot.cut(slot)
    contour = [
        (-34.5, 5),
        (-25.2, 5),
        (-25.2, 16),
        (-24.9, 20.5),
        (-24.8, 26.6),
        (-29, 26.6),
        (-29, 20.5),
        (-32, 8),
    ]
    ribs = [yz_profile(a, b, contour) for a, b in ((-8.7, -6.35), (6.35, 8.7))]
    saddle = box(-10.2, 10.2, -29, -23.1, 20.9, 26.6)
    combined = foot.fuse(saddle, *ribs).clean()
    # Lower profiles stay outside the service bezel, the upper land is R26.
    combined = combined.cut(cylinder(26, 9, (0, 0, 19.0)))
    combined = combined.cut(cylinder(4.7, 22, (0, -31, 6.05)))
    for sx in (-6.65, 6.65):
        combined = combined.cut(cylinder(2.09, 6, (sx, -34, 24), (0, 1, 0)))
        combined = combined.cut(cylinder(1.12, 11, (sx, -31, 24), (0, 1, 0)))
    return combined.clean()


def nutplate():
    block = box(-9.1, 9.1, -25, -20.25, 22.05, 26.6)
    block = block.intersect(cylinder(23.80, 8, (0, 0, 20.0)))
    for sx in (-6.65, 6.65):
        block = block.cut(cylinder(1.02, 10, (sx, -28, 24), (0, 1, 0)))
    return block.clean()


def saddle_screw(sx):
    # Socket screw axis +Y. Nominal M2×8 thread and a 1.5 AF drive.
    base = cylinder(0.995, 8.03, (sx, -28.03, 24), (0, 1, 0))
    head = cylinder(1.9, 2, (sx, -30, 24), (0, 1, 0))
    socket = (
        hex_tool(0, 0, 0, 1.5, 1.03)
        .rotate((0, 0, 0), (1, 0, 0), -90)
        .translate((sx, -30.05, 24))
    )
    return base.fuse(head).cut(socket).clean()


# The station frame exactly matches installed.py's normalized roll.
cy = -0.900 / math.hypot(0.900, 0.436)
cz = -0.436 / math.hypot(0.900, 0.436)
cx = (0, -cz, cy)
normal = (-1, 0, 0)
plane = cq.Plane(origin=(-42, -15, 99), xDir=cx, normal=normal)
shoe_y = -15 + cy * (-31)
shoe_z = 99 + cz * (-31)


def bridge():
    # Two yoke jaws grip the existing focus reference carriage. All screw and
    # thread axes are in new material. Upper screws insert from world +Z.
    flange = box(-48, -35.65, 6, 26, 68, 72)
    for sy in (10, 22):
        flange = flange.cut(cylinder(1.7, 5, (-44.9, sy, 67.8)))
    # Exterior guide positively limits transverse walking; an opposing hook
    # on the lower jaw leaves 0.20 mm clearance to the inside wall.
    stop = box(-42.3, -40.95, 7, 24.5, 63, 68.4)
    web = yz_profile(
        -40.75,
        -36.25,
        [(6.5, 70), (22.5, 70), (18.5, 84), (18.5, 111.5), (7.2, 113.5), (10, 84)],
    )
    shoe = box(-9.2, 9.2, -38, -24, -5.75, 0).located(plane.location)
    guides = [
        box(a, b, -35.2, -26.8, -0.15, 0.75).located(plane.location)
        for a, b in ((-9.2, -8.45), (8.45, 9.2))
    ]
    total = flange.fuse(stop, web, shoe, *guides).clean()
    # M4×0.7-6H thread envelope. The STEP intentionally uses nominal-major
    # Ø4.1, so the visual screw can be inserted without modeling threads.
    total = total.cut(cylinder(2.05, 24, (-49, shoe_y, shoe_z), (1, 0, 0))).clean()
    return total


def keeper():
    k = box(-48, -35.6, 6, 26, 55.5, 60)
    lip = box(-35.61, -33.65, 8.5, 17.0, 57.5, 64.5)
    k = k.fuse(lip).clean()
    for sy in (10, 22):
        k = k.cut(cylinder(1.52, 6, (-44.9, sy, 55)))
    return k.clean()


def screw(sy):
    # ISO 4762 M3×16, 2.5 AF key. Smooth thread convention.
    base = cylinder(1.49, 16.03, (-44.9, sy, 56))
    head = cylinder(2.75, 3, (-44.9, sy, 72))
    return base.fuse(head).cut(hex_tool(-44.9, sy, 73.65, 2.5, 1.5)).clean()


def export():
    CAD.mkdir(exist_ok=True)
    parts = {
        "short-fork": fork(),
        "upper-bridge": bridge(),
        "lower-keeper": keeper(),
        "m3-front": screw(10),
        "m3-rear": screw(22),
        "nutplate": nutplate(),
        "m2-left": saddle_screw(-6.65),
        "m2-right": saddle_screw(6.65),
    }
    for name, shape in parts.items():
        assert shape.isValid() and len(shape.Solids()) == 1, (name, len(shape.Solids()))
        cq.exporters.export(
            shape, str(CAD / (name + ".stl")), tolerance=0.02, angularTolerance=0.1
        )
        if not name.startswith(("m3-", "m2-")):
            cq.exporters.export(shape, str(CAD / (name + ".step")))
        print(name, round(shape.Volume(), 3))


if __name__ == "__main__":
    export()
