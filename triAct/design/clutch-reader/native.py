"""Fit the common internal pickup to the exact nine-drive workstation; add an isolated bench scene."""

from pathlib import Path
import hashlib
import json
import sys

import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parent
sys.path.insert(0, str(HERE))
import geometry as g

BASE = DESIGN / "integrated-stage/review/Workstation.blend"
OUT = HERE / "review/Clutch-reader.blend"
PREFIX = "CR | "


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def mat(name, rgb, metal):
    k = PREFIX + name
    if k in bpy.data.materials:
        return bpy.data.materials[k]
    v = bpy.data.materials.new(k)
    v.use_nodes = True
    v.diffuse_color = (*rgb, 1)
    b = v.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = 0.32
    return v


def subtract(o, cutter):
    bpy.context.view_layer.objects.active = o
    mod = o.modifiers.new("CR first-article deck machining", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = cutter
    with bpy.context.temp_override(object=o, active_object=o):
        bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cutter, do_unlink=True)


def deck_holes(deck):
    # The purchased headed screw is recessed 0.01; preserve a positive under-head seat
    # at a Ø2.98 x90° countersink. Clearance drill continues through the true deck.
    for x, y in g.FOOT_HOLES:
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=96, radius=0.86, depth=3.2, location=(x, y, 20.45)
        )
        subtract(deck, bpy.context.object)
        bpy.ops.mesh.primitive_cone_add(
            vertices=96,
            radius1=1.57,
            radius2=0.805,
            depth=0.765,
            location=(x, y, 19.49 + 0.3825),
        )
        subtract(deck, bpy.context.object)


def part_mesh(name, v, f):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(v.tolist(), [], f.tolist())
    mesh.update()
    return mesh


def make_obj(name, v, f, material, groups):
    o = bpy.data.objects.new(name, part_mesh(name, v, f))
    o.data.materials.append(material)
    for col in groups:
        col.objects.link(o)
    return o


def duplicate(collection, o):
    clone = o.copy()
    clone.name = "Bench | " + o.name
    collection.objects.link(clone)
    return clone


def install():
    materials = {
        k: mat(k, rgb, met)
        for k, rgb, met in [
            ("coded steel", (0.24, 0.31, 0.36), 0.78),
            ("machined aluminium", (0.38, 0.51, 0.52), 0.75),
            ("plated steel", (0.62, 0.66, 0.70), 0.87),
            ("sensor", (0.033, 0.037, 0.044), 0.12),
            ("PCB", (0.040, 0.29, 0.17), 0.27),
        ]
    }
    mesh = np.load(HERE / "cad/native-meshes.npz")
    rows = json.loads((HERE / "cad/parts.json").read_text())
    fork = bpy.data.objects["LP | " + g.FORK_NAME]
    deck = bpy.data.objects["LP | " + g.DECK_NAME]
    groups = list(deck.users_collection)
    assert len(groups) == 6, groups
    # Make original source fields available to the common-geometry checks.
    fork.data = part_mesh(PREFIX + "coded release fork", mesh["CR01v"], mesh["CR01f"])
    fork.data.materials.append(materials["coded steel"])
    fork["pickup_part"] = "CR01"
    # These objects live inside instanced collections; link deck temporarily into the
    # active layer so Blender can perform actual holes before saving on all nine axes.
    host = bpy.context.scene.collection
    host.objects.link(deck)
    deck_holes(deck)
    host.objects.unlink(deck)
    deck["pickup_part"] = "E03+"
    added = [fork, deck]
    for k, r in rows.items():
        if k == "CR01":
            continue
        color = {
            "6061-T6": "machined aluminium",
            "FR4": "PCB",
            "stainless": "plated steel",
            "optical mould": "sensor",
        }[r["material"]]
        o = make_obj(
            PREFIX + r["name"], mesh[k + "v"], mesh[k + "f"], materials[color], groups
        )
        o["pickup_part"] = k
        o["assembly_group"] = "Clutch reader"
        added.append(o)
    return added


def bench(added):
    ctx = bpy.context
    scene = bpy.data.scenes.new("Clutch pickup | bench detail")
    scene.world = bpy.data.worlds.new("Clutch pickup | neutral world")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (
        0.64,
        0.71,
        0.76,
        1,
    )
    scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.56
    group = bpy.data.collections.new("Bench | section below controller PCB")
    scene.collection.children.link(group)
    part_names = [
        "Spindle | 01 Integral output spindle",
        "Spindle | 02 Sliding D dog collar",
        "Service | 45T bronze idler with fixed dogs",
        "Spindle | 06 Lower bearing bridge",
        "Spindle | 08 Lower keeper plate",
        "Spindle | lower idler thrust washer",
        "Spindle | upper idler thrust washer",
        "Cartridge | Removable thumb cap",
        "Cartridge | M1.2 retaining screw",
    ]
    selected = added + [
        o for o in bpy.data.objects if o.get("service_fit_part") in part_names
    ]
    duplicates = [
        duplicate(group, o)
        for o in selected
        if o.get("electrical_assembly") != "main" or o.get("land_ref") == "J5"
    ]
    # Keep the actual local termination substrate in the section view, so
    # the viewer sees where each of the five leads is soldered.
    controller = next(
        o
        for o in bpy.data.objects
        if o.get("service_fit_part") == "Integrated PCB | 0.80 mm FR4"
    )
    board = duplicate(group, controller)
    board.data = controller.data.copy()
    ctx.window.scene = scene
    bpy.ops.mesh.primitive_cube_add(size=1, location=(16.0, 10.00, 40.24))
    trim = bpy.context.object
    trim.dimensions = (4.40, 8.50, 2.0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    mod = board.modifiers.new("Local motherboard section", "BOOLEAN")
    mod.operation = "INTERSECT"
    mod.solver = "EXACT"
    mod.object = trim
    with ctx.temp_override(active_object=board, object=board):
        bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(trim, do_unlink=True)
    lifted = [
        o
        for o in duplicates
        if o.get("pickup_part") == "CR01"
        or o.get("service_fit_part")
        in {
            "Spindle | 02 Sliding D dog collar",
            "Cartridge | Removable thumb cap",
            "Cartridge | M1.2 retaining screw",
        }
    ]
    for o in lifted:
        z = o.location.z
        for f, rise in (
            (1, 0),
            (30, 1.175),
            (59, 2.35),
            (75, 2.35),
            (104, 1.175),
            (133, 0),
        ):
            o.location.z = z + rise
            o.keyframe_insert(data_path="location", index=2, frame=f)
        for curve in o.animation_data.action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
    for f, title in (
        (1, "ENG"),
        (30, "TRANSIT"),
        (59, "RELEASED"),
        (104, "RETURN"),
        (133, "ENG again"),
    ):
        scene.timeline_markers.new(title, frame=f)
    scene.frame_start = 1
    scene.frame_end = 133
    scene.frame_set(1)
    cam = bpy.data.cameras.new("Section detail lens")
    o = bpy.data.objects.new("Clutch | bench camera", cam)
    scene.collection.objects.link(o)
    pos = Vector((52, -38, 50))
    target = Vector((9.2, 2.7, 30.2))
    o.location = pos
    o.rotation_euler = (target - pos).to_track_quat("-Z", "Y").to_euler()
    cam.type = "ORTHO"
    cam.ortho_scale = 44
    cam.clip_start = 0.2
    cam.clip_end = 1000
    scene.camera = o
    for label, pos, power, size in (
        ("key", (34, -42, 76), 39000, 38),
        ("fill", (-20, 36, 59), 27000, 33),
        ("rim", (0, -12, 81), 17000, 21),
    ):
        data = bpy.data.lights.new("Clutch | " + label, "AREA")
        data.energy = power
        data.shape = "DISK"
        data.size = size
        ob = bpy.data.objects.new("Clutch | " + label, data)
        scene.collection.objects.link(ob)
        ob.location = pos
        ob.rotation_euler = (target - ob.location).to_track_quat("-Z", "Y").to_euler()
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 0.001
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1400
    scene.render.resolution_y = 960
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.filepath = "//First-article.png"
    scene["display_scope"] = (
        "Service section. Jacket, handwheel, upper bearing and populated controller are visible in the complete installed scene."
    )
    return scene


def main():
    assert sha(BASE) == g.NATIVE_SHA
    bpy.ops.wm.open_mainfile(filepath=str(BASE))
    installed = bpy.context.scene
    fitted = install()
    import electrical

    fitted.extend(electrical.install())
    if (HERE / "harness.py").exists():
        import harness

        fitted.extend(harness.add_to_blend())
    detail = bench(fitted)
    installed["Clutch reader revision"] = (
        "CR01 integral coded shifter, CR02 fixed head mount"
    )
    installed["Clutch reader donor"] = g.NATIVE_SHA
    bpy.context.window.scene = detail
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT), compress=True)


if __name__ == "__main__":
    main()
