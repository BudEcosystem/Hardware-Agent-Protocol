"""Independent park contact added to the two existing printable focus clamp members."""

import importlib.util
import math
from pathlib import Path

import bpy
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
spec = importlib.util.spec_from_file_location(
    "reference_parts", HERE.parent / "focus-reference/build.py"
)
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)
from build import box, boolean, finish_print  # noqa: E402
from travel import SCENE  # noqa: E402

X = 35.4
PIN_Z = 112.5
CENTER = -2.85
CAM_Z = PIN_Z - CENTER
BASE = 6.40
PEAK = 7.60
HALF = 0.14
SLOPE = 1.45
OP = 7.50
FREE = 7.05


def add(obj, family, suffix, color="metal"):
    obj.name = "PK | " + suffix
    obj["focus_family"] = family
    obj["source_role"] = suffix
    obj.data.materials.append(bpy.data.materials["Reference " + color])
    collection.objects.link(obj)
    return obj


def union(a, b):
    return boolean(a, b, "UNION")


def cut(a, b):
    return boolean(a, b, "DIFFERENCE")


def xslot(name, y, z, lo, hi):
    # Rounded rectangle around two M1.6 clearance screws. Allows both Z and Y setting.
    pts = []
    for y1, z1, ang in (
        (y + 0.58, z - 0.30, -90),
        (y + 0.58, z + 0.30, 0),
        (y - 0.58, z + 0.30, 90),
        (y - 0.58, z - 0.30, 180),
    ):
        for i in range(10):
            q = math.radians(ang + 90 * i / 9)
            pts.append((y1 + 0.94 * math.cos(q), z1 + 0.94 * math.sin(q)))
    return reference.yz_profile(name, lo, hi, pts)


if __name__ == "__main__":
    bpy.ops.wm.open_mainfile(
        filepath=str(HERE.parent / "focus-reference/review/Focus-reference.blend")
    )
    scene = bpy.data.scenes[SCENE]
    collection = bpy.data.collections["Focus reference attachment"]
    temp = bpy.data.scenes.new("Park machining")
    bpy.context.window.scene = temp
    frame = bpy.data.objects["FR | gearbox right frame"]
    cam = bpy.data.objects["FR | stage clamp and twin cams"]
    for part in (frame, cam):
        temp.collection.objects.link(part)
    union(frame, box("front mast", 28.45, 31.05, -1.6, 0.85, 101.4, 110.85))
    union(frame, box("forward bracket", 27.8, 31.4, -16.4, -0.3, 104.7, 108.4))
    ear = box("park ear", X - 6.1, X - 2.9, -18.7, -8.55, 107.75, 121.6)
    for z in (PIN_Z - 1.35, PIN_Z + 5.15):
        cut(ear, xslot("field adjustment", -13, z, X - 6.3, X - 2.7))
    union(frame, ear)
    union(cam, box("front cam rail", X - 1.65, 41.35, -5.45, -2.9, 127.35, 130.15))
    spread = (PEAK - BASE) / SLOPE
    z = [
        CAM_Z - 1.15,
        CAM_Z - HALF - spread,
        CAM_Z - HALF,
        CAM_Z + HALF,
        CAM_Z + HALF + spread,
        130.05,
    ]
    y = [BASE, BASE, PEAK, PEAK, BASE, BASE]
    profile = list(
        reversed(
            [(-3.15, z[0])] + [(-yy, zz) for yy, zz in zip(y, z)] + [(-3.15, z[-1])]
        )
    )
    union(cam, reference.yz_profile("raised park island", X - 1.7, X + 1.7, profile))
    for part, name, rot in (
        (frame, "fixed-right-park-frame", Matrix.Identity(4)),
        (cam, "stage-park-cams", Matrix.Rotation(math.pi / 2, 4, "Y")),
    ):
        finish_print(part)
        reference.stl(part, OUT / (name + ".stl"), rot)
    case = box("plunger switch", X - 2.9, X + 2.9, -14.5, -8, PIN_Z - 4.5, PIN_Z + 8.3)
    for i, z1 in enumerate((PIN_Z - 1.35, PIN_Z + 5.15)):
        cut(
            case,
            reference.axial(
                "vendor mounting hole",
                "X",
                (0, -13, z1),
                1.10 if i == 0 else 1.0,
                X - 3.1,
                X + 3.1,
            ),
        )
        stud = reference.axial("screw", "X", (0, -13, z1), 0.79, X - 9.1, X + 3.02)
        union(
            stud,
            reference.axial("screw head", "X", (0, -13, z1), 1.52, X + 2.90, X + 4.2),
        )
        cut(
            stud,
            reference.axial(
                "socket", "X", (0, -13, z1), 1.3 / math.sqrt(3), X + 3.4, X + 4.3, 6
            ),
        )
        add(stud, "fixed", f"M1.6 screw {i + 1}")
        nut = reference.axial(
            "nut", "X", (0, -13, z1), 3.2 / math.sqrt(3), X - 7.45, X - 6.1, 6
        )
        cut(nut, reference.axial("thread", "X", (0, -13, z1), 0.8, X - 7.55, X - 6))
        add(nut, "fixed", f"M1.6 nut {i + 1}")
    add(case, "fixed", "D2F-01F", "sensor")
    tip = add(
        box("plunger nose", X - 1, X + 1, -8, -FREE, PIN_Z - 0.60, PIN_Z + 0.60),
        "plunger",
        "park plunger",
        "readout",
    )
    tip["drive_axis"] = "-Y"
    # Positive snap changeover at the service tail. Leads require strain relief on the fixed frame.
    for name, gpio, z1 in (
        ("COM", "GP3", PIN_Z - 3.22),
        ("NO", "GP5", PIN_Z + 1.86),
        ("NC", "GP4", PIN_Z + 6.94),
    ):
        q = add(
            box("contact tail", X - 0.2, X + 0.2, -18.1, -14.5, z1 - 0.35, z1 + 0.35),
            "fixed",
            name + " " + gpio,
        )
        q["contact"] = name
        q["wire"] = gpio
    for o in list(temp.collection.objects):
        temp.collection.objects.unlink(o)
    bpy.context.window.scene = scene
    bpy.data.scenes.remove(temp)
    scene["park_measurement"] = (
        "PK contact at X35.4/Z112.5. Plunger moves in -Y. Fit the 3-wire local sense harness to the labeled terminals."
    )
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Focus-park.blend"), compress=True)
