"""Machine the replacement finger pockets and maintain the actual contact surfaces throughout the native exchange."""

import math
import bpy
import numpy as np
from mathutils import Matrix


def linear(action):
    if action:
        for curve in action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"


def biased(o, control, x=True, y=True):
    con = o.constraints.new("COPY_LOCATION")
    con.name = "Transfer dock | independent fixture shift"
    con.target = control
    con.use_offset = True
    con.use_x = x
    con.use_y = y
    con.use_z = False


def mill(o, bounds=None, axis=None):
    if bounds:
        lo, hi = np.asarray(bounds)
        bpy.ops.mesh.primitive_cube_add(size=1, location=(lo + hi) / 2)
        cut = bpy.context.object
        cut.dimensions = hi - lo
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    else:
        p, q, r = axis
        d = np.asarray(q) - p
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=48, radius=r, depth=np.linalg.norm(d), location=(np.asarray(p) + q) / 2
        )
        cut = bpy.context.object
        from mathutils import Vector

        cut.rotation_euler = Vector(d).to_track_quat("Z", "Y").to_euler()
    mod = o.modifiers.new("Fit pocket or tapped hole", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.object = cut
    mod.solver = "EXACT"
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cut, do_unlink=True)


def machining():
    for o in list(bpy.data.objects):
        if o.name.startswith("Jaw • compliant edge pad"):
            bpy.data.objects.remove(o, do_unlink=True)
    for o in list(bpy.data.objects):
        if not o.name.startswith("Jaw • finger"):
            continue
        s = -1 if o.parent.name == "Slide jaw near" else 1
        for x0, x1, r in [(-43.12, -39.58, 13.73), (-39.58, -28.94, 14.37)]:
            low, high = sorted([-32 + s * 11.50, -32 + s * r])
            mill(o, ((x0, low, 155.14), (x1, high, 156.72)))
        for x in (-42.30, -40.52):
            mill(o, axis=((x, -32 + s * 12.37, 156), (x, -32 + s * 16.30, 156), 0.51))
    for n in ("Gripper • cantilever", "Gripper • slider guide", "Gripper • slider guide.001"):
        o = bpy.data.objects[n]
        mill(o, ((-39.99, -33.52, 157.15), (-37.85, -30.48, 164.40)))
    mill(
        bpy.data.objects["Gripper • insulated top"],
        ((-57.85, -33.83, 163.45), (-55.15, -30.17, 165.1)),
    )
    mill(
        bpy.data.objects["Gripper • cantilever"],
        axis=((-56.50, -32, 161.90), (-56.50, -32, 163.55), 0.69),
    )


def attach_face(o, group):
    name = {"near": "Slide jaw near", "far": "Slide jaw far", "heel": "Slide transfer Y"}[group]
    o.parent = bpy.data.objects[name]
    o.matrix_parent_inverse = o.parent.matrix_world.inverted()


def add_flex_key(o, group, part):
    # The CAD leaves are sampled in their free configuration. Evaluate the
    # prescribed fixed-guided displacement analytically on those very vertices.
    if not any(
        t in part
        for t in ("leaf 1", "leaf 2", "flexure shoe", "silicone edge", "heel shoe", "end pad")
    ):
        return None
    o.shape_key_add(name="Unloaded")
    k = o.shape_key_add(name="Contact stroke 1 mm")
    for pt in k.data:
        x, y, z = pt.co
        if group == "heel":
            a = min(1.0, max(0.0, (164.15 - z) / 7.8)) if "leaf " in part else 1.0
            pt.co.x -= a * a * (3 - 2 * a)
        else:
            a = min(1.0, max(0.0, (x + 39.6) / 8.3)) if "leaf " in part else 1.0
            pt.co.y += (1 if group == "far" else -1) * a * a * (3 - 2 * a)
    return k


def install(s, g, mats, create, root, controls):
    import json

    machining()
    for o in list(bpy.data.objects):
        if o.name.startswith(
            ("Stage X vernier", "Vernier graduation", "Stage register •", "Slide register •")
        ) or o.name in ("Slide retainer flexure", "XY datum | Two-axis carriage reading position"):
            biased(o, controls["receiver"])
        if o.name.startswith(("Stage holder •", "Stage clip servo", "Clip servo •")) and (
            not o.parent or o.parent.name != "Slide retainer flexure"
        ):
            biased(o, controls["receiver"])
        if o.name == "Stage Y carriage":
            biased(o, controls["receiver"], x=False)
    glass = bpy.data.objects["Specimen slide on stage"]
    offset = controls["glass"]
    biased(glass, offset)
    data = np.load(root / "cad/contact.npz")
    rows = json.loads((root / "cad/contact-index.json").read_text())
    flex = {"near": [], "far": [], "heel": []}
    for key, name in rows.items():
        group, part = name.split(" / ")
        material = (
            "pad"
            if any(t in name for t in ("silicone", "urethane"))
            else "steel"
            if "leaf" in name or "screw" in name
            else "frame"
        )
        o = create(
            "Dock | " + name, data[key + "freev"], data[key + "freef"], mats[material], g, group
        )
        attach_face(o, group)
        f = add_flex_key(o, group, part)
        if f:
            flex[group].append(f)
    # Contact is released before a glass-free return. Between lateral travel
    # and the cassette mouth the sprung faces equilibrate at the reference lane.
    samples = [
        (1, 0.30, 0.23),
        (7, 0.30, 0.23),
        (27, 0.30, 0),
        (90, 0.30, 0),
        (130, 0.30, 0),
        (134, 0.40, 0),
        (196, 0.40, 0),
        (268, 0.40, 0),
        (282, 0.40, 0),
        (291.875, 0.40, 0),
        (292, 0.30, 0),
        (295, 0.30, 0.23),
        (312, 0.30, 0.23),
        (314, 0.30, 0.23),
        (320, 0, 0),
        (1800, 0, 0),
        (1830, 0.30, 0.23),
        (1890, 0.30, 0.23),
        (1920, 0, 0),
    ]
    axis = [j[0] for j in samples]
    X, Y = (np.asarray(samples).T)[1:]
    for fr, dx, dy in samples:
        offset.location = (dx, dy, 0)
        offset.keyframe_insert("location", frame=fr)
    linear(offset.animation_data.action)

    def at(o, axis, fr):
        return o.animation_data.action.fcurves.find("location", index=axis).evaluate(fr)

    for fr in list(range(1, 313)) + [314, 320, 350, 1800, 1830, 1860, 1890, 1920, 1950]:
        gx = at(glass, 0, fr) + float(np.interp(fr, axis, X))
        gy = at(glass, 1, fr) + float(np.interp(fr, axis, Y))
        tx = at(bpy.data.objects["Slide transfer X"], 0, fr)
        ty = at(bpy.data.objects["Slide transfer Y"], 1, fr)
        delta_y = gy - (-32 + ty)
        side_contact = (
            abs(gy - ty + 32) < 1.9 and -31.20 + tx < gx + 37.5 and -29.20 + tx > gx - 37.5
        )
        for group, sg in [("near", -1), ("far", 1)]:
            jaw = bpy.data.objects["Slide jaw " + group]
            opening = sg * at(jaw, 1, fr)
            val = max(0, 0.48 + sg * delta_y - opening) if side_contact else 0.0
            for f in flex[group]:
                f.value = min(1.0, val)
                f.keyframe_insert("value", frame=fr)
        compression = max(0.0, (-36.9 + tx) - (gx - 37.5)) if abs(delta_y) < 1.9 else 0.0
        for f in flex["heel"]:
            f.value = min(1.0, compression)
            f.keyframe_insert("value", frame=fr)
    for items in flex.values():
        for f in items:
            linear(f.id_data.animation_data.action)
