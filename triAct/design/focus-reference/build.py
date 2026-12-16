"""Install a removable focus-reference attachment in a copy of the R4 Gemko design fixture."""

import argparse
import hashlib
import math
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from build import box, circle, extrude, boolean, finish_print, clone  # noqa: E402
from travel import SCENE  # noqa: E402

P = "FR | "
DX, DY = -11.0, -5.0
FORK_Y = DY - 7.0


def relocate(q, dx=DX, dy=DY):
    q.data.transform(Matrix.Translation((dx, dy, 0)))
    return q


OLD = (
    "Focus reference •",
    "datum •",
    "ceiling •",
    "Moving stage • reference flag",
    "Reference flag •",
)
COLORS = {
    "fixed": (0.25, 0.32, 0.33),
    "moving": (0.82, 0.75, 0.57),
    "cam": (0.88, 0.37, 0.083),
    "metal": (0.55, 0.64, 0.68),
    "pad": (0.11, 0.13, 0.12),
    "sensor": (0.115, 0.135, 0.17),
    "readout": (0.37, 0.67, 0.67),
}
SWITCHES = (("lower", 54.0, 1, -6.0), ("upper", 65.0, -1, 2.0))
PIN_Z = 115.0
BEAM = (55.0 + DX, FORK_Y, 103.5)
TRAVEL = (-6.5, 2.5)
START = (-3.9, -1.8)
HOME = -3.0


def join(a, *tools):
    for q in tools:
        boolean(a, q, "UNION")
    return a


def cut(a, *tools):
    for q in tools:
        boolean(a, q, "DIFFERENCE")
    return a


def axial(name, axis, center, r, lo, hi, n=64):
    # Local radial coordinates are cyclic: X uses Y,Z; Y uses Z,X; Z uses X,Y.
    obj = circle(name, 0, 0, r, lo, hi, n)
    i = "XYZ".index(axis)
    for v in obj.data.vertices:
        x, y, z = v.co[:]
        q = [0.0, 0.0, 0.0]
        q[i] = z
        q[(i + 1) % 3] = center[(i + 1) % 3] + x
        q[(i + 2) % 3] = center[(i + 2) % 3] + y
        v.co = q
    obj.data.update()
    return obj


def yz_profile(name, x0, x1, points):
    # Using the cyclic mapping (Y,Z,X) keeps normals outward.
    p = extrude(name, points, x0, x1)
    for v in p.data.vertices:
        y, z, x = v.co[:]
        v.co = (x, y, z)
    p.data.update()
    return p


def slotx(name, center, r, yhalf, x0, x1):
    _, y, z = center
    points = []
    for off, angle in ((yhalf, -math.pi / 2), (-yhalf, math.pi / 2)):
        for v in np.linspace(angle, angle + math.pi, 33):
            points.append((y + off + r * math.cos(v), z + r * math.sin(v)))
    return yz_profile(name, x0, x1, points)


def cam_y(side, u):
    # Select the outer edge of the 1.2 mm vertical contact pad.
    _, _, sign, trip = side
    center = PIN_Z + sign * 0.60 - trip
    return min(12.65, max(11.45, 12.50 + sign * 0.30 * (u - center)))


def make_cam(side):
    _, x, sign, trip = side
    center = PIN_Z + sign * 0.60 - trip
    z = sorted(
        [109.3, center + (11.45 - 12.5) / (sign * 0.30), center + (0.15) / (sign * 0.30), 131.0]
    )
    return yz_profile(
        "endpoint cam",
        x - 1.7,
        x + 1.7,
        [(8.0, z[0]), *[(cam_y(side, h), h) for h in z], (8.0, z[-1])],
    )


def stl(q, path, mat):
    c = clone(q)
    c.data.transform(mat)
    v = np.array([p.co[:] for p in c.data.vertices])
    c.location = tuple(-np.r_[(v.max(0)[:2] + v.min(0)[:2]) * 0.5, v.min(0)[2]])
    bpy.ops.object.select_all(action="DESELECT")
    c.select_set(True)
    bpy.context.view_layer.objects.active = c
    bpy.ops.wm.stl_export(
        filepath=str(path),
        export_selected_objects=True,
        use_scene_unit=False,
        forward_axis="Y",
        up_axis="Z",
    )
    bpy.data.objects.remove(c, do_unlink=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--source", type=Path, default=HERE.parent / "review/TriAct.blend")
    a = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(a.source.resolve()))
    scene = bpy.data.scenes[SCENE]
    bpy.context.window.scene = scene
    for q in list(bpy.data.objects):
        if q.name.startswith(OLD):
            bpy.data.objects.remove(q, do_unlink=True)
    temp = bpy.data.scenes.new("Reference parts")
    bpy.context.window.scene = temp
    made = []
    mats = {}
    for group, color in COLORS.items():
        mat = bpy.data.materials.new("Reference " + group)
        mat.diffuse_color = (*color, 1)
        mats[group] = mat

    def part(q, name, family, color, slug=None, rot=None):
        q.name = P + name
        q["focus_family"] = family
        q["source_role"] = name
        q.data.materials.append(mats[color])
        if name.startswith(("fork ", "TCST", "opaque ", "shim ")):
            relocate(q, DX, FORK_Y)
        if name.startswith(("lower ", "upper ")):
            relocate(q)
        if slug:
            finish_print(q)
            stl(q, out / (slug + ".stl"), Matrix.Identity(4) if rot is None else rot)
        made.append(q)
        return q

    def bolt(name, axis, ctr, r, low, high, head_radius, head_high, family, af):
        stud = axial("screw", axis, ctr, r, low, high + 0.03)
        join(stud, axial("head", axis, ctr, head_radius, high, head_high))
        cut(
            stud,
            axial("socket", axis, ctr, af / math.sqrt(3), head_high - 0.70, head_high + 0.1, 6),
        )
        return part(stud, name, family, "metal")

    # Two fixed C jaws wrap the gearbox, clearing the longer fixed C-arm front/rear.
    for s in (-1, 1):
        right = s > 0

        def bx(name, x0, x1, y0, y1, z0, z1):
            xx = sorted([s * x0, s * x1])
            return box(name, *xx, y0, y1, z0, z1)

        outline = [
            (0.4, 0),
            (9, 0),
            (9, 1),
            (40.8, 1),
            (40.8, 106.5),
            (9, 106.5),
            (9, 107.5),
            (0.4, 107.5),
            (0.4, 99.5),
            (9, 99.5),
            (9, 100.5),
            (35.3, 100.5),
            (35.3, 7),
            (9, 7),
            (9, 8),
            (0.4, 8),
        ]
        if s < 0:
            outline = [(-x, y) for x, y in reversed(outline)]
        jaw = extrude("one piece C jaw", outline, 60, 68)
        for cy in (4.0, 103.5):
            cut(jaw, axial("M3 clearance", "X", (0, cy, 64), 1.67, -10, 10))
            if not right:
                cut(jaw, axial("M3 nut well", "X", (0, cy, 64), 5.7 / math.sqrt(3), -9.1, -6.5, 6))
        # The right frame carries a spine clear of the original focus handwheels.
        if right:
            join(
                jaw,
                box("riser", 35.7, 40.7, 11, 17, 66, 110.5),
                box("spine arm", 36.1, 40.7, -5, 15.0, 99.2, 104.0),
                box("switch arm", 35, 41, 9.5, 15.8, 106, 109.3),
                relocate(box("upper beam", 46.0, 68.1, 15.5, 23.8, 106.0, 109.3)),
                relocate(box("optical crossbar", 36.1, 68.7, 7.8, 15.1, 99.2, 101.8), DX, FORK_Y),
            )
            for _, x, _, _ in SWITCHES:
                # Independent Y slots allow measured operating position adjustment.
                shelf = box("limit mounting ear", x - 6.1, x - 2.90, 13.45, 23.5, 107.5, 124.3)
                for z in (PIN_Z - 1.35, PIN_Z + 5.15):
                    cut(shelf, slotx("adjusting slot", (0, 18, z), 0.93, 0.65, x - 6.3, x - 2.7))
                join(jaw, relocate(shelf))
            cradle = box("fork flange anchor", 42.0, 68.0, 8.2, 11.5, 99.4, 107.4)
            for dx in (-9.5, 9.5):
                cut(cradle, axial("fork bore", "Y", (55 + dx, 0, 103.5), 1.15, 8, 11.7))
            for dx in (-3.8, 3.8):
                cut(cradle, box("lead port", 55 + dx - 1.05, 55 + dx + 1.05, 8, 12, 101.4, 105.6))
            join(jaw, relocate(cradle, DX, FORK_Y))
            join(
                jaw,
                box("pointer bracket", 48.7, 50.0, 2.55, 9.8, 118.4, 119.6),
                yz_profile(
                    "pointer fin", 49.7, 51.9, [(2.45, 118.5), (3.15, 119.0), (2.45, 119.5)]
                ),
            )
        part(
            jaw,
            "gearbox right frame" if right else "gearbox left jaw",
            "fixed",
            "fixed",
            "fixed-right-frame" if right else "fixed-left-jaw",
        )
        for i, cy in enumerate((37.0, 67.0), 1):
            part(
                bx("liner", 34.50, 35.30, cy - 5, cy + 5, 61.2, 66.8),
                f"liner {s:+d} {i}",
                "fixed",
                "pad",
                "liner-gauge" if right and i == 1 else None,
                Matrix.Rotation(math.pi / 2, 4, "Y"),
            )
    for i, cy in enumerate((4.0, 103.5), 1):
        # Both parts have boss material out to x9 and meet the washer/head and nut.
        bolt(f"yoke M3 screw {i}", "X", (0, cy, 64), 1.49, -11.0, 9.0, 11.8 / 4, 11.7, "fixed", 2.5)
        nut = axial("nut", "X", (0, cy, 64), 5.5 / math.sqrt(3), -8.9, -6.5, 6)
        cut(nut, axial("M3 thread convention", "X", (0, cy, 64), 1.5, -9, -6.4))
        part(nut, f"yoke nut {i}", "fixed", "metal")
    # Plate clamp approaches the unused right rear corner. Its lower shoe touches
    # the deck underside. The recessed captive nut loads a replaceable pressure pad.
    moving = box("lower shoe", 53, 62, 19.0, 34.8, 140.2, 144.0)
    join(
        moving,
        box("back of clamp", 53, 62, 30.3, 35.5, 141.1, 161.6),
        box("upper shoe", 53, 62, 17.3, 35.5, 157.7, 162.1),
        box("stage arm", 53.0, 59.0, 1.0, 23.0, 132.3, 142.4),
        box("arm elbow", 53.0, 57.0, 0.5, 5.1, 128.2, 135.0),
        relocate(box("transverse cam rail", 49, 68.2, 4.8, 10.7, 127.2, 130.5)),
    )
    cut(
        moving,
        axial("pressure screw bore", "Z", (57.5, 21.1, 0), 1.67, 157.5, 162.3),
        axial("captive nut well", "Z", (57.5, 21.1, 0), 5.68 / math.sqrt(3), 157.65, 160.20, 6),
    )
    for side in SWITCHES:
        join(moving, relocate(make_cam(side)))
    # Two scale cuts on the front of the upper cam, visible beside the fixed pointer.
    for lo, hi in ((120.70, 120.90), (122.80, 123.00)):
        cut(moving, box("park band witness", 52.55, 55.45, 2.9, 3.35, lo, hi))
    # Optical shim has two independent M1.6 fasteners, accessible below the plate.
    join(moving, relocate(box("blade anchorage", 51.0, 54.60, -3.4, 14.5, 122, 130.2), DX, FORK_Y))
    for z in (124.0, 128.4):
        cut(
            moving,
            relocate(axial("shim screw pilot", "X", (0, 0.2, z), 0.70, 50.9, 54.8), DX, FORK_Y),
        )
    part(
        moving,
        "stage clamp and twin cams",
        "moving",
        "moving",
        "stage-clamp-cams",
        Matrix.Rotation(math.pi / 2, 4, "Y"),
    )
    nut = axial("nut", "Z", (57.5, 21.1, 0), 5.5 / math.sqrt(3), 157.8, 160.2, 6)
    cut(nut, axial("nut bore", "Z", (57.5, 21.1, 0), 1.5, 157.6, 160.3))
    part(nut, "pressure M3 nut", "moving", "metal")
    bolt(
        "pressure M3 screw", "Z", (57.5, 21.1, 0), 1.49, 155.75, 163.75, 2.85, 166.55, "moving", 2.5
    )
    part(
        axial("pressure foot", "Z", (57.5, 21.1, 0), 2.65, 155.0, 155.75),
        "pressure pad",
        "moving",
        "pad",
        "pressure-pad",
    )
    blade = box("opaque shim", 54.60, 55.40, -3.40, 3.80, 106.50, 130.4)
    for z in (124.0, 128.4):
        cut(blade, axial("M1.6 shim clearance", "X", (0, 0.2, z), 0.87, 54.4, 55.6))
        bolt(f"shim M1.6 at {z:.1f}", "X", (0, 0.2, z), 0.79, 51.4, 55.4, 1.5, 56.65, "moving", 1.3)
    part(
        blade,
        "opaque 0.80 blade",
        "moving",
        "metal",
        "opaque-blade-gauge",
        Matrix.Rotation(math.pi / 2, 4, "Y"),
    )
    # Side-facing slot: optical axis along X, usable optical edge crosses in Z.
    sensor = box("flange", 42.75, 67.25, 5.10, 8.20, 100.35, 106.65)
    for dx in (-9.5, 9.5):
        cut(sensor, axial("vendor mount", "Y", (55 + dx, 0, 103.5), 1.65, 4.9, 8.4))
        # Head faces the flange from the front. A separate rear nut clamps the support.
        fast = axial("sensor bolt", "Y", (55 + dx, 0, 103.5), 0.99, 4.9, 13.1)
        join(fast, axial("sensor head", "Y", (55 + dx, 0, 103.5), 1.85, 3.3, 5.1))
        cut(fast, axial("drive recess", "Y", (55 + dx, 0, 103.5), 1.5 / math.sqrt(3), 3.2, 4.12, 6))
        part(fast, f"fork M2 screw {dx:+.1f}", "fixed", "metal")
        nut = axial("sensor nut", "Y", (55 + dx, 0, 103.5), 4 / math.sqrt(3), 11.5, 13.1, 6)
        cut(nut, axial("thread", "Y", (55 + dx, 0, 103.5), 1.0, 11.4, 13.2))
        part(nut, f"fork M2 nut {dx:+.1f}", "fixed", "metal")
    join(
        sensor,
        box("left tower", 49.05, 53.45, -2.60, 5.4, 100.35, 106.65),
        box("right tower", 56.55, 60.95, -2.60, 5.4, 100.35, 106.65),
    )
    part(sensor, "TCST2202 fork", "fixed", "sensor")
    for x in (51.2, 58.8):
        for z in (102.23, 104.77):
            part(
                box("sensor lead", x - 0.20, x + 0.20, 8.20, 16.0, z - 0.225, z + 0.225),
                f"fork lead {x} {z}",
                "fixed",
                "metal",
            )
    # Omron D2F-01F pin-plunger microload switches. Local body length is Z;
    # holes span 6.50 along Z and push axis is +Y, perpendicular to the cam.
    for label, x, sign, trip in SWITCHES:
        case = box("microswitch case", x - 2.9, x + 2.9, 13.0, 19.5, PIN_Z - 4.5, PIN_Z + 8.3)
        for j, z in enumerate((PIN_Z - 1.35, PIN_Z + 5.15)):
            cut(
                case,
                axial("vendor pin bore", "X", (0, 18, z), 1.10 if j == 0 else 1.0, x - 3, x + 3),
            )
            bolt(
                label + f" switch M1.6 screw {j+1}",
                "X",
                (0, 18, z),
                0.79,
                x - 9.1,
                x + 2.9,
                1.52,
                x + 4.2,
                "fixed",
                1.3,
            )
            nut = axial("switch nut", "X", (0, 18, z), 3.2 / math.sqrt(3), x - 7.45, x - 6.1, 6)
            cut(nut, axial("thread", "X", (0, 18, z), 0.8, x - 7.55, x - 6.0))
            part(nut, label + f" switch nut {j+1}", "fixed", "metal")
        part(case, label + " D2F-01F", "fixed", "sensor")
        # The physical plunger moves with the maximum cam face across its width.
        y = max(12.05, cam_y((label, x, sign, trip), PIN_Z + sign * 0.60))
        part(
            box("tip", x - 1.0, x + 1.0, y, 13.0, PIN_Z - 0.60, PIN_Z + 0.60),
            label + " plunger",
            "plunger",
            "readout",
        )
        for j, z in enumerate((PIN_Z - 3.22, PIN_Z + 1.86, PIN_Z + 6.94)):
            part(
                box("contact lead", x - 0.20, x + 0.20, 19.5, 23.0, z - 0.35, z + 0.35),
                label + f" terminal {j+1}",
                "fixed",
                "metal",
            )

    # Schematic-scale pigtails terminate on the correct switch contact and on the
    # retained R4 junction face. Each NC channel carries its own sealed far-end R.
    def wire(name, points, r):
        curve = bpy.data.curves.new(name, "CURVE")
        curve.dimensions = "3D"
        curve.resolution_u = 1
        curve.bevel_depth = r
        curve.bevel_resolution = 2
        curve.use_fill_caps = True
        spline = curve.splines.new("POLY")
        spline.points.add(len(points) - 1)
        for pt, xyz in zip(spline.points, points):
            pt.co = (*xyz, 1)
        q = bpy.data.objects.new(name, curve)
        temp.collection.objects.link(q)
        bpy.context.view_layer.objects.active = q
        q.select_set(True)
        bpy.ops.object.convert(target="MESH")
        q.select_set(False)
        return q

    for i, (name, localx, sign, trip) in enumerate(SWITCHES):
        x = localx + DX
        for j, (zz, contact) in enumerate(((PIN_Z - 3.22, "COM"), (PIN_Z + 6.94, "NC"))):
            cx = x + 0.7 * j
            cy = 23.2 + 0.8 * i + 1.45 * j
            endx = 60.0 + 3 * i + 1.35 * j
            endz = 86.0 + 1.24 * j
            path = [(x, 23 + DY, zz), (x, cy - 0.7, zz), (cx, cy, zz - 0.4)]
            if j:
                # 2.2k end resistor is insulated at the switch, in series with NC.
                path += [(cx, cy, zz - 2.0)]
                res = axial("EOL", "Z", (cx, cy, 0), 0.69, zz - 4.7, zz - 2.0)
                part(res, "Loop " + name + " 2k2 insulated EOL", "fixed", "cam")
                part(wire("tail", path, 0.36), "Loop " + name + " NC to EOL", "fixed", "metal")
                path = [(cx, cy, zz - 4.7)]
            path += [
                (cx, cy, 64.2 + 1.05 * j),
                (cx, cy + 2.0, 62.2 + 1.05 * j),
                (cx, 78, 62.2 + 1.05 * j),
                (endx, 86, 78.3 + 1.05 * j),
                (endx, 88, endz),
                (endx, 90, endz),
            ]
            line = part(
                wire("insulated loop", path, 0.39),
                "Loop " + name + " " + contact + " hard loop",
                "fixed",
                "pad",
            )
            line["trunk_pin"] = 41 + i * 2 + j
    # Install only the finished editable members in the same instanced stand collection.
    target = bpy.data.collections.new("Focus reference attachment")
    bpy.data.collections["Installed system"].children.link(target)
    for q in made:
        for col in list(q.users_collection):
            col.objects.unlink(q)
        target.objects.link(q)
    bpy.context.window.scene = scene
    bpy.data.scenes.remove(temp)
    # Flat DXF complements the printed gauge. Sheet thickness is specified on the drawing.
    dxf = ["0", "SECTION", "2", "ENTITIES"]
    xy = [(0.0, 0.0), (7.2, 0.0), (7.2, 23.9), (0.0, 23.9), (0.0, 0.0)]
    for p1, p2 in zip(xy, xy[1:]):
        dxf += [
            "0",
            "LINE",
            "8",
            "PROFILE",
            "10",
            str(p1[0]),
            "20",
            str(p1[1]),
            "11",
            str(p2[0]),
            "21",
            str(p2[1]),
        ]
    for zz in (17.5, 21.9):
        dxf += ["0", "CIRCLE", "8", "HOLES", "10", "3.6", "20", str(zz), "40", ".87"]
    (out / "opaque-blade-mm.dxf").write_text("\n".join(dxf + ["0", "ENDSEC", "0", "EOF"]) + "\n")
    scene["focus_baseline_sha256"] = hashlib.sha256(a.source.read_bytes()).hexdigest()
    scene["focus_study"] = "Independent slotted home fork and dual hard-trip cams; nominal pose"
    scene.frame_set(1)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "Focus-reference.blend"), compress=True)


if __name__ == "__main__":
    main()
