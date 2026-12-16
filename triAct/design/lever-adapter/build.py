"""Build the U-TR30-2 selector fixture around the unchanged R4 small-cup drive, in mm."""

from pathlib import Path
import hashlib
import importlib.util
import math
import sys

import bpy
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
BASE = HERE.parent / "review/TriAct.blend"
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
spec = importlib.util.spec_from_file_location(
    "reference_parts", HERE.parent / "focus-reference/build.py"
)
ref = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ref)
from build import box, extrude, finish_print

axial, join, cut = ref.axial, ref.join, ref.cut
PITCH_R, MODULE, GEAR_X, GEAR_Z = 12.5, 1.25, 174.0, 43.5
# The fixture's closed knob centre is an independent adjustable installation datum.
CLOSED, ROD_Y, ROD_Z = 103.0, -18.0, 25.5
PITCH_Z = GEAR_Z - PITCH_R
POD_ORIGIN = (GEAR_X, 33.0, GEAR_Z)
POD_MATRIX = Matrix(
    ((0, -1, 0, GEAR_X), (0, 0, 1, 33), (-1, 0, 0, GEAR_Z), (0, 0, 0, 1))
)
COLORS = {
    "body": (0.64, 0.65, 0.60),
    "optic": (0.17, 0.26, 0.28),
    "frame": (0.095, 0.19, 0.21),
    "drive": (0.62, 0.68, 0.65),
    "release": (0.84, 0.34, 0.12),
    "metal": (0.36, 0.41, 0.43),
    "polymer": (0.09, 0.105, 0.10),
    "brass": (0.60, 0.40, 0.20),
    "glass": (0.21, 0.44, 0.47),
}
PARTS = {}


def cylinder(axis, center, r, a, b, n=64):
    return axial("tool", axis, center, r, a, b, n)


def bx(x0, x1, y0, y1, z0, z1):
    return box("tool", x0, x1, y0, y1, z0, z1)


def ring(axis, center, rin, rout, a, b, n=64):
    return cut(
        cylinder(axis, center, rout, a, b, n),
        cylinder(axis, center, rin, a - 0.2, b + 0.2, n),
    )


def part(name, obj, color, group="fixed", stl=None, orientation=None):
    obj.name = name
    obj.data.materials.append(mats[color])
    obj["mechanism"] = group
    obj["role"] = name
    if stl:
        finish_print(obj)
        obj["print_file"] = stl
        ref.stl(
            obj,
            OUT / (stl + ".stl"),
            orientation if orientation is not None else Matrix.Identity(4),
        )
        PARTS[stl] = obj
    return obj


def dshaft(axis, center, r, a, b, flat):
    q = cylinder(axis, center, r, a, b)
    assert axis == "Y"
    x, y, z = center
    return cut(q, bx(x + flat, x + r + 2, a - 0.5, b + 0.5, z - r - 1, z + r + 1))


def xz_poly(name, points, y0, y1):
    # XZ polygons are counter-clockwise viewed from -Y. Extrude towards -Y.
    q = extrude(name, points, -y1, -y0)
    for v in q.data.vertices:
        x, z, my = v.co[:]
        v.co = (x, -my, z)
    return q


def add_screw(name, axis, center, r, lo, hi, head_r, head_side, group="fixed"):
    outside = lo if head_side < 0 else hi
    pair = (
        (outside - 2.1, outside + 0.05)
        if head_side < 0
        else (outside - 0.05, outside + 2.1)
    )
    obj = join(cylinder(axis, center, r, lo, hi), cylinder(axis, center, head_r, *pair))
    return part(name, obj, "metal", group)


def host():
    # Dimensioned forehead/body extent and reference surfaces from guide 9-2. Sight-path
    # externals are keepout approximations; no internal optical surfaces are claimed.
    part(
        "Tube housing · drawing-datum envelope",
        bx(-87.5, 87.5, -60.6, 43.5, 0, 47.9),
        "body",
        "host",
    )
    part(
        "TV flange · upper face at 62.5",
        ring("Z", (0, 0, 0), 19, 30, 47.9, 62.5),
        "optic",
        "host",
    )
    for side in (-1, 1):
        start = Vector((31 * side, -42, 30))
        end = start + Vector((0, -109, 62.93))
        obj = cylinder("Z", (0, 0, 0), 18.5, 0, (end - start).length)
        obj.data.transform(
            Matrix.Translation(start)
            @ (end - start).to_track_quat("Z", "Y").to_matrix().to_4x4()
        )
        part(
            ("Left" if side < 0 else "Right") + " ocular · 62 mm IPD proxy",
            obj,
            "optic",
            "host",
        )
    # Cylinder ends at right face when inward; hidden shaft extends into the instrument.
    part(
        "Selector shank · external projection fixture",
        cylinder("X", (0, ROD_Y, ROD_Z), 2.9, 0, CLOSED - 4.9),
        "metal",
        "selector",
    )
    part(
        "Selector knob · 8.6 x 10 fixture",
        cylinder("X", (0, ROD_Y, ROD_Z), 4.3, CLOSED - 5, CLOSED + 5),
        "polymer",
        "selector",
    )


def reaction():
    bar = bx(-100, 99, 47, 59, 13, 27)
    for x in (-95, 94):
        cut(bar, cylinder("Z", (x, 53, 0), 2.15, 12, 28))
    part("Aluminium reaction bar · drilled 199 x 12 x 14", bar, "metal")
    for sign, x in ((-1, -95), (1, 94)):
        block = bx(x - 5.5, x + 5.5, 2, 61, 8, 31)
        cut(
            block,
            bx(
                -101 if sign < 0 else 87,
                -89 if sign < 0 else 100,
                46.8,
                59.2,
                12.8,
                27.2,
            ),
            cylinder("Z", (x, 53, 0), 2.15, 7, 32),
        )
        if sign < 0:
            for y in (9, 34):
                cut(block, cylinder("X", (0, y, 21), 3.015, -101, -88))
            part("Left pressure jaw", block, "frame", stl="left-jaw")
        else:
            # The right jaw and base are one mechanical frame. Both shaft supports
            # join the plate underneath the translating rack.
            cut(block, bx(95.5, 100.5, -12, 16, 8.95, 31.5))
            join(
                block,
                bx(92.8, 227.5, -38, 54, 3, 9.0),
                bx(90, 95.5, -10.5, 17, 8.6, 18.5),
                bx(183, 191, -12, 17, 8.6, 18.5),
            )
            for y in (-5, 10):
                cut(block, cylinder("X", (0, y, 14), 3.1, 89.8, 191.3))
                cut(block, cylinder("Z", (187, y, 0), 1.7, 16.6, 18.8))
                part(
                    "Guide lock insert " + str(y),
                    ring("Z", (187, y, 0), 1.0, 1.68, 17.12, 18.5),
                    "brass",
                )
                part(
                    "Guide retaining screw " + str(y),
                    cylinder("Z", (187, y, 0), 0.97, 17.0, 19.0),
                    "metal",
                )
            # Paired 625 supports and axial shoulders. Rack passes between them.
            for a, b in ((-34, -29), (15, 20)):
                seat = bx(163, 185, a, b, 8.7, 53)
                cut(seat, cylinder("Y", (GEAR_X, 0, GEAR_Z), 8.1, a - 0.2, b + 0.2))
                shoulder = (
                    ring("Y", (GEAR_X, 0, GEAR_Z), 6.2, 9.5, b - 0.02, b + 1.0)
                    if a < 0
                    else ring("Y", (GEAR_X, 0, GEAR_Z), 6.2, 9.5, a - 1.0, a + 0.02)
                )
                join(block, seat, shoulder)
            # Keep rack separating load local to the mesh. The travelling nut body
            # finishes inboard of this support; its toothed strip passes over the pad.
            join(block, bx(172, 179, 4.8, 16.1, 20.0, 23.0))
            part(
                "Replaceable acetal rack support",
                bx(172, 179, 4.8, 11.2, 23.0, 25.2775),
                "polymer",
            )
            # Support for original M4 stay/shoe. Brass tapped insert seats from rear.
            join(block, bx(210, 228, 25, 33, 8.7, 51.8))
            cut(block, cylinder("Y", (220, 0, GEAR_Z), 2.8, 24.8, 33.2))
            cut(block, cylinder("Z", (x, 53, 0), 2.15, 2.8, 31.3))
            part(
                "Right reaction jaw and bearing frame",
                block,
                "frame",
                stl="sidecar-frame",
            )
        bottom = 8 if sign < 0 else 3
        add_screw(
            ("Left" if sign < 0 else "Right") + " through bolt",
            "Z",
            (x, 53, 0),
            1.98,
            bottom - 4.5,
            31,
            3.5,
            1,
        )
        part(
            ("Left" if sign < 0 else "Right") + " beam nut",
            ring("Z", (x, 53, 0), 1.97, 4.1, bottom - 3.5, bottom, 6),
            "metal",
        )
    for y in (9, 34):
        part(
            "Right bonded isolation pad " + str(y),
            bx(87.5, 88.5, y - 5, y + 5, 14, 27),
            "polymer",
        )
        part(
            "Left swivel shoe " + str(y),
            bx(-89.5, -87.5, y - 5, y + 5, 14, 27),
            "polymer",
        )
        part(
            "Jaw threaded insert " + str(y),
            ring("X", (0, y, 21), 1.98, 3.00, -100.45, -90),
            "brass",
        )
        add_screw(
            "Jaw clamp screw " + str(y), "X", (0, y, 21), 1.95, -109.5, -89.5, 4, -1
        )
    for x in (-82, 82):
        part(
            "Rear register spacer " + str(x),
            bx(x - 5, x + 5, 43.5, 47, 15, 24),
            "polymer",
        )
    part(
        "Stay threaded M4 insert",
        ring("Y", (220, 0, GEAR_Z), 2.03, 2.79, 25.5, 33),
        "brass",
    )


def transmission():
    for y in (-5, 10):
        part("Guide rail " + str(y), cylinder("X", (0, y, 14), 3, 90, 191), "metal")
    for y in (-34, 15):
        part(
            "625 outer race " + str(y),
            ring("Y", (GEAR_X, 0, GEAR_Z), 5.9, 8, y, y + 5),
            "metal",
        )
        part(
            "625 inner race " + str(y),
            ring("Y", (GEAR_X, 0, GEAR_Z), 2.5, 5.9, y, y + 5),
            "drive",
            "rotor",
        )
    # Finished Ø5 journals and D-flat through pinion hub. Exact race/rolling elements
    # and thread helices on the commercial fasteners are omitted.
    shaft = dshaft("Y", (GEAR_X, 0, GEAR_Z), 2.50, -6.0, 15.05, 1.92)
    join(
        shaft,
        cylinder("Y", (GEAR_X, 0, GEAR_Z), 2.50, -38.5, -5.99),
        cylinder("Y", (GEAR_X, 0, GEAR_Z), 2.50, 15, 31.2),
        cylinder("Y", (GEAR_X, 0, GEAR_Z), 8.00, 30.9, 43.05),
    )
    part("Steel stepped journal and 16 mm drive stub", shaft, "metal", "rotor")
    for y in (-36.0, 20):
        part(
            "External shaft collar " + str(y),
            ring("Y", (GEAR_X, 0, GEAR_Z), 2.49, 4.7, y, y + 2),
            "metal",
            "rotor",
        )
    r = PITCH_R
    m = MODULE
    pa = math.radians(20)
    n = 20
    rb, ra, rr = r * math.cos(pa), r + m, r - 1.25 * m
    inv = lambda t: t - math.atan(t)

    def hw(rad):
        return (
            math.pi / (2 * n)
            + math.tan(pa)
            - pa
            - inv(math.sqrt(max(0, (rad / rb) ** 2 - 1)))
            - 0.05 / r
        )

    outline = []
    for i in range(n):
        mid = -math.pi / 2 + i * math.tau / n
        radii = [rb + (ra - rb) * j / 12 for j in range(13)]
        flanks = [(mid - math.pi / n, rr), (mid - hw(rb), rr)]
        flanks += [(mid - hw(rad), rad) for rad in radii]
        flanks += [(mid + hw(rad), rad) for rad in radii[::-1]] + [(mid + hw(rb), rr)]
        outline.extend(
            (GEAR_X + rad * math.cos(v), GEAR_Z + rad * math.sin(v))
            for v, rad in flanks
        )
    gear = xz_poly("20T cutter", outline, 4, 12)
    join(gear, cylinder("Y", (GEAR_X, 0, GEAR_Z), 6.55, -5.0, 13.65))
    cut(
        gear,
        cylinder("Y", (GEAR_X, 0, GEAR_Z), 2.59, -5.2, 13.9),
        cylinder("X", (0, -0.6, GEAR_Z), 2.02, GEAR_X + 1.5, GEAR_X + 7.0),
    )
    part(
        "Pinion brass M3 insert",
        ring("X", (0, -0.6, GEAR_Z), 1.46, 2.0, GEAR_X + 2.8, GEAR_X + 6.35),
        "brass",
        "rotor",
    )
    part(
        "Pinion set screw to shaft flat",
        cylinder("X", (0, -0.6, GEAR_Z), 1.45, GEAR_X + 1.92, GEAR_X + 6.3),
        "metal",
        "rotor",
    )
    part(
        "20T module 1.25 pinion",
        gear,
        "brass",
        "rotor",
        "pinion",
        Matrix.Rotation(math.pi / 2, 4, "X"),
    )
    # Matched 20 degree straight rack flanks. Tooth centres are half-pitch
    # from the bottom gear tooth at the zero displacement, both at pitch height.
    p = math.pi * m
    centers = [GEAR_X + (k + 0.5) * p for k in range(-19, 9)]
    rt = PITCH_Z - 1.25 * m
    tip = PITCH_Z + m
    half0 = p / 4 - 0.05
    hroot = half0 + (PITCH_Z - rt) * math.tan(pa)
    htip = half0 - (tip - PITCH_Z) * math.tan(pa)
    low, high = centers[0] - p / 2, centers[-1] + p / 2
    outline = [(low, rt - 4), (high, rt - 4), (high, rt)]
    for v in reversed(centers):
        outline.extend(
            [(v + hroot, rt), (v + htip, tip), (v - htip, tip), (v - hroot, rt)]
        )
    outline.append((low, rt))
    rack = xz_poly("rack teeth", outline, 4, 12)
    join(
        rack,
        bx(CLOSED - 6, CLOSED + 6, -10, 14, 9.4, 26.0),
        bx(CLOSED - 6.5, CLOSED + 6.5, -11.5, -4, 22.5, 27.8),
    )
    for y in (-5, 10):
        cut(rack, cylinder("X", (0, y, 14), 3.25, CLOSED - 6.7, CLOSED + 6.7))
    for x in (CLOSED - 3.8, CLOSED + 3.8):
        cut(rack, cylinder("Z", (x, -8.7, 0), 1.75, 22.1, 28))
    part("Rack carriage and guide bushings", rack, "drive", "slider", "rack-carriage")
    fork = bx(CLOSED - 7, CLOSED + 7, ROD_Y - 6.2, ROD_Y + 6.2, 18.5, 32.4)
    # The fork drops over the existing knob with the cross-bolt removed. Its two
    # cheeks catch the end faces in opposite directions, clear of the central shank.
    cut(
        fork,
        bx(CLOSED - 5.3, CLOSED + 5.3, ROD_Y - 4.65, ROD_Y + 4.65, 18, 30.15),
        bx(CLOSED - 7.2, CLOSED - 5.1, ROD_Y - 3.25, ROD_Y + 3.25, 18, 28.75),
        cylinder("Y", (CLOSED, 0, 19.8), 1.1, ROD_Y - 6.5, ROD_Y + 6.5),
    )
    join(fork, bx(CLOSED - 10, CLOSED + 10, -12.2, -5.6, 27.8, 32.4))
    # A common slot takes the two fixing screws; the fork sets +/-3.5 axially.
    slot = join(
        bx(CLOSED - 7.3, CLOSED + 7.3, -9.82, -7.58, 27.5, 32.8),
        cylinder("Z", (CLOSED - 7.3, -8.7, 0), 1.12, 27.5, 32.8),
        cylinder("Z", (CLOSED + 7.3, -8.7, 0), 1.12, 27.5, 32.8),
    )
    cut(fork, slot)
    for x in (CLOSED - 3.8, CLOSED + 3.8):
        add_screw(
            "Fork M2 fixing " + str(x),
            "Z",
            (x, -8.7, 0),
            0.96,
            24,
            32.4,
            1.9,
            1,
            "slider",
        )
        part(
            "M2 fork insert " + str(x),
            ring("Z", (x, -8.7, 0), 0.98, 1.72, 24, 27.8),
            "brass",
            "slider",
        )
    part(
        "Lift-off selector fork",
        fork,
        "release",
        "slider",
        "selector-fork",
        Matrix.Rotation(math.pi, 4, "X"),
    )
    add_screw(
        "Captive cross-bolt",
        "Y",
        (CLOSED, 0, 19.8),
        0.98,
        -25.9,
        -11.8,
        1.9,
        1,
        "slider",
    )
    part(
        "M2 cross-bolt nut",
        ring("Y", (CLOSED, 0, 19.8), 0.98, 2.28, -25.9, -24.2, 6),
        "metal",
        "slider",
    )


def rig(name, pos):
    o = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(o)
    o.location = pos
    return o


def transform_source(obj, parent, matrix):
    obj.parent = parent
    obj.matrix_parent_inverse = parent.matrix_world.inverted()
    obj.matrix_basis = matrix


def add_pod(rotor):
    with bpy.data.libraries.load(str(BASE)) as (src, dst):
        dst.collections = ["Installed • shared drive core", "Cup.Small"]
    motor_root = rig("Native motor axis", POD_MATRIX @ Vector((-15.5, 0, 0)))
    bpy.context.view_layer.update()
    for col in dst.collections:
        for src in list(col.all_objects):
            obj = src.copy()
            obj.name = "R4 | " + src.name
            bpy.context.scene.collection.objects.link(obj)
            group = src.get("assembly_group")
            prefix = src.name
            moving = group in ("Cup", "Manual") or prefix.startswith(
                (
                    "small •",
                    "Output •",
                    "Output bearing • inner race",
                    "Sensor • encoder wheel",
                    "Sensor • code strip",
                    "Gear • 45T",
                    "Clutch • sliding",
                    "Clutch • fixed drive dog",
                    "Clutch • free-running gear sleeve",
                    "Clutch • selector groove",
                    "Clutch • lifting",
                )
            )
            motor = prefix.startswith(("Gear • 17T", "Motor • pinion shaft"))
            obj["mechanism"] = (
                "shared_motor"
                if motor
                else "shared_output" if moving else "shared_static"
            )
            obj["original_part"] = src.name
            base = POD_MATRIX @ src.matrix_basis
            if motor or moving:
                transform_source(obj, motor_root if motor else rotor, base)
            else:
                obj.parent = None
                obj.matrix_world = base
    return motor_root


# Frame, rack displacement, equivalent pinion pitch-line movement, selector displacement.
# Reversal first transfers the loaded tooth flank, then the far face of the lift-off fork.
KEYS = [
    (1, 0, -0.1, 0.3),
    (2, 0, 0.1, 0.3),
    (3, 0.6, 0.7, 0.3),
    (35, 30.6, 30.7, 30.3),
    (46, 30.6, 30.7, 30.3),
    (79, 60.6, 60.7, 60.3),
    (90, 60.6, 60.7, 60.3),
    (91, 60.6, 60.5, 60.3),
    (92, 60.0, 59.9, 60.3),
    (156, 0, -0.1, 0.3),
]


def main():
    global mats
    bpy.ops.wm.read_factory_settings(use_empty=True)
    OUT.mkdir(exist_ok=True)
    scene = bpy.context.scene
    scene.name = "BX selector · external retrofit"
    mats = {}
    for n, c in COLORS.items():
        mat = bpy.data.materials.new(n)
        mat.diffuse_color = (*c, 1)
        mats[n] = mat
    host()
    reaction()
    transmission()
    rack = rig("Linear drive · travel datum", (0, 0, 0))
    selector = rig("Selector · captured rod", (0, 0, 0))
    rotor = rig("Drive · pinion axis", (GEAR_X, 0, GEAR_Z))
    bpy.context.view_layer.update()
    for obj in list(scene.objects):
        group = obj.get("mechanism")
        if group in ("slider", "selector"):
            transform_source(
                obj, rack if group == "slider" else selector, obj.matrix_world.copy()
            )
        if group == "rotor":
            transform_source(obj, rotor, obj.matrix_world.copy())
    motor = add_pod(rotor)
    for frame, u, rolling, rod in KEYS:
        rack.location.x = u
        selector.location.x = rod
        rotor.rotation_euler.y = -rolling / PITCH_R
        motor.rotation_euler.y = rolling / PITCH_R * 45 / 17
        for obj, attr in (
            (rack, "location"),
            (selector, "location"),
            (rotor, "rotation_euler"),
            (motor, "rotation_euler"),
        ):
            obj.keyframe_insert(attr, frame=frame)
    for obj in (rack, selector, rotor, motor):
        for fc in obj.animation_data.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
    scene.frame_end = 156
    scene.frame_set(35)
    scene["reference_sha256"] = hashlib.sha256(BASE.read_bytes()).hexdigest()
    scene["study"] = (
        "60 mm trial excursion. Detent positions and force require physical commissioning."
    )
    scene.render.engine = "BLENDER_WORKBENCH"
    shade = scene.display.shading
    shade.color_type = "MATERIAL"
    shade.light = "STUDIO"
    shade.show_shadows = True
    shade.show_cavity = True
    shade.cavity_type = "WORLD"
    shade.background_type = "WORLD"
    scene.world = bpy.data.worlds.new("Neutral studio")
    scene.world.color = (0.77, 0.80, 0.80)
    target = Vector((94, -17, 48))
    direction = Vector((0.8, 1.3, 0.82))
    cam = bpy.data.objects.new(
        "Assembly camera", bpy.data.cameras.new("Technical isometric")
    )
    scene.collection.objects.link(cam)
    cam.location = target + direction * 320
    cam.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 490
    scene.camera = cam
    scene.render.resolution_x = 1250
    scene.render.resolution_y = 780
    scene.render.resolution_percentage = 100
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.region_3d.view_perspective = "CAMERA"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(
        filepath=str(OUT / "Push-pull-adapter.blend"), compress=True
    )
    if "--render" in sys.argv:
        for fname, focus, view, scale in (
            ("installed", target, direction, 490),
            ("mechanism", Vector((149, -1, 29)), Vector((0.65, -1.15, 1.0)), 190),
        ):
            cam.location = focus + view * 300
            cam.rotation_euler = (-view).to_track_quat("-Z", "Y").to_euler()
            cam.data.ortho_scale = scale
            scene.render.filepath = str(OUT / (fname + ".png"))
            bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
