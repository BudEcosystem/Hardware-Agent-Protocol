"""Independent shaft, pinion and hand-output demonstrator using installed meshes."""

import bpy, math, json, hashlib
from pathlib import Path
from mathutils import Vector, Matrix

P = Path(__file__).resolve().parent


def add_scene(source, allobjects, collections):
    s = bpy.data.scenes.new("Rotor witness | independent motion")
    g = bpy.data.collections.new("Rotor witness | coupled and slipped controls")
    s.collection.children.link(g)

    def pivot(n, x):
        o = bpy.data.objects.new(n, None)
        g.objects.link(o)
        o.location = (x, 0, 0)
        o.empty_display_size = 2.0
        return o

    rot = pivot("Phase demo | true motor", -15.5)
    pin = pivot("Phase demo | friction pinion", -15.5)
    out = pivot("Phase demo | hand output", 0)
    fork = pivot("Phase demo | selector lift", 0)
    shift = pivot("Phase demo | sliding output collar", 0)
    shift.parent = out

    def duplicate(o, who=None):
        clone = o.copy()
        clone.name = "Phase demo | " + o.name
        clone.animation_data_clear()
        g.objects.link(clone)
        if who:
            clone.parent = who
            clone.matrix_parent_inverse = Matrix.Translation(-who.location)
        return clone

    rows = json.loads((P / "cad/parts.json").read_text())
    for k, o in allobjects.items():
        if k in rows and rows[k]["group"] in ("rotor", "shaft"):
            duplicate(o, rot)
        elif not k.startswith(("Bare ", "Wire ")) and k not in (
            "RR05",
            "F1",
            "F2",
            "N1",
            "N2",
            "RR06",
            "JKT",
        ):
            duplicate(o)
    for n, grp in [
        ("Service | 17T steel split pinion", pin),
        ("Service | DIN84 M1.2 x 4", pin),
        ("Service | 45T bronze idler with fixed dogs", None),
        ("Spindle | 01 Integral output spindle", out),
        ("Spindle | 02 Sliding D dog collar", shift),
        ("Spindle | 03 Tapped selector fork", fork),
    ]:
        ob = bpy.data.objects.get("LP | " + n)
        if ob:
            duplicate(ob, grp)

    def at(fr, rotdeg, pindeg, outdeg, h):
        for o, ang in [(rot, rotdeg), (pin, pindeg), (out, outdeg)]:
            o.rotation_euler.z = math.radians(ang)
            o.keyframe_insert("rotation_euler", frame=fr)
        for o in (fork, shift):
            o.location.z = h
            o.keyframe_insert("location", frame=fr)

    at(1, 0, 0, 0, 0)
    at(20, 0, 0, 0, 2.35)
    at(60, 0, 0, 90, 2.35)
    at(100, 22.5, 0, 90, 2.35)
    s.frame_end = 100
    s.frame_set(1)
    s["case_timeline"] = (
        "1 seated; 20 released; 60 +90 degree hand output with actual motor held; 100 deliberate clamped-pinion slip with actual rotor advanced 22.5 degrees while pinion holds."
    )
    for o in (rot, pin, out, shift, fork):
        for c in o.animation_data.action.fcurves:
            for key in c.keyframe_points:
                key.interpolation = "LINEAR"
    s.world = source.world
    return s


def check():
    scene = bpy.data.scenes["Rotor witness | independent motion"]
    bpy.context.window.scene = scene
    plus = next(o for o in scene.objects if "N42 cube 3" in o.name)
    anchor = bpy.data.objects["Phase demo | true motor"]
    pin = bpy.data.objects["Phase demo | friction pinion"]
    hand = bpy.data.objects["Phase demo | hand output"]
    result = []
    for fr in (1, 20, 60, 100):
        scene.frame_set(fr)
        d = bpy.context.evaluated_depsgraph_get()
        ov = plus.evaluated_get(d)
        corners = [ov.matrix_world @ Vector(p) for p in ov.bound_box]
        v = sum(corners, Vector((0, 0, 0))) / len(corners) - Vector((-15.5, 0, 0))
        actual = math.degrees(math.atan2(v.y, v.x))
        result.append(
            (
                fr,
                actual,
                math.degrees(pin.evaluated_get(d).rotation_euler.z),
                math.degrees(hand.evaluated_get(d).rotation_euler.z),
            )
        )
    assert abs(result[2][1] - result[0][1]) < 1.0e-4 and abs(result[2][3] - 90) < 1.0e-4
    assert (
        abs((result[3][1] - result[2][1]) - 22.5) < 1.0e-4
        and abs(result[3][2]) < 1.0e-5
    )
    n = Path(bpy.data.filepath)
    res = {
        "native_sha256": hashlib.sha256(n.read_bytes()).hexdigest(),
        "frame_rotor_target_azimuth_pinion_angle_handwheel_angle_deg": result,
        "meaning": "Actual native magnet centre stayed fixed through manual output rotation and moved with the shaft under deliberately simulated pinion slip. Electrical commutation reference and operating error are unmeasured.",
    }
    (P / "review/phase-motion.json").write_text(json.dumps(res, indent=2) + "\n")


if __name__ == "__main__":
    check()
