"""Build editable product-review scenes in Blender 4.5 LTS.

blender -b -P studio.py -- --output ./review/TriAct.blend
blender -b ./review/TriAct.blend -P render.py -- --all
"""

import argparse
import math
from pathlib import Path
import sys

import bpy
from mathutils import Euler, Vector

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

ANGLES = (0, 0, 0)


def inst(collection, scene, name, at=(0, 0, 0), angles=ANGLES):
    o = bpy.data.objects.new(name, None)
    o.instance_type = "COLLECTION"
    o.instance_collection = collection
    o.empty_display_type = "PLAIN_AXES"
    o.empty_display_size = 4
    scene.collection.objects.link(o)
    o.location = at
    o.rotation_euler = Euler([math.radians(a) for a in angles])
    return o


def ground_instance(obj):
    # Models which sit at an angle have irregular silhouettes; find the
    # lowest mesh vertex with the very same transforms used for rendering.
    bpy.context.view_layer.update()
    rot = obj.rotation_euler.to_matrix()
    col = obj.instance_collection
    bottom = math.inf
    for part in col.all_objects:
        if part.type == "MESH" and not part.hide_render:
            transform = rot.to_4x4() @ part.matrix_world
            bottom = min(bottom, min((transform @ v.co).z for v in part.data.vertices))
    if math.isfinite(bottom):
        obj.location.z = -bottom


def frame_single(scene, instance, margin=0.12):
    """Center an isolated item in camera space, including all of its stay."""
    bpy.context.view_layer.update()
    cam = scene.camera
    q = cam.rotation_euler.to_quaternion()
    right, up = q @ Vector((1, 0, 0)), q @ Vector((0, 1, 0))
    xs, ys = [], []
    for src in instance.instance_collection.all_objects:
        if src.type != "MESH" or src.hide_render:
            continue
        m = instance.matrix_world @ src.matrix_world
        for v in src.bound_box:
            point = m @ Vector(v)
            xs.append(right.dot(point))
            ys.append(up.dot(point))
    shift_x = (max(xs) + min(xs)) * 0.5 - right.dot(cam.location)
    shift_y = (max(ys) + min(ys)) * 0.5 - up.dot(cam.location)
    cam.location += right * shift_x + up * shift_y
    aspect = scene.render.resolution_x / scene.render.resolution_y
    cam.data.ortho_scale = max(max(xs) - min(xs), (max(ys) - min(ys)) * aspect) / (
        1 - margin
    )


def surface_finishes():
    for mat in bpy.data.materials:
        if not mat.use_nodes:
            continue
        if not any(
            token in mat.name.lower()
            for token in (
                "polymer",
                "porcelain",
                "elastomer",
                "blasted",
                "rubber",
                "pa12",
                "graphite",
            )
        ):
            continue
        tree = mat.node_tree
        shader = tree.nodes.get("Principled BSDF")
        if not shader:
            continue
        coord = tree.nodes.new("ShaderNodeTexCoord")
        grain = tree.nodes.new("ShaderNodeTexNoise")
        grain.label = "Mould and bead-blast micrograin"
        grain.inputs["Scale"].default_value = 4.5
        grain.inputs["Detail"].default_value = 1.5
        tree.links.new(coord.outputs["Object"], grain.inputs["Vector"])
        bump = tree.nodes.new("ShaderNodeBump")
        bump.inputs["Distance"].default_value = 0.035
        bump.inputs["Strength"].default_value = 0.145
        tree.links.new(grain.outputs["Fac"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])


def scene_new(name):
    sc = bpy.data.scenes.new(name)
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 0.001
    sc.unit_settings.length_unit = "MILLIMETERS"
    return sc


def camera(sc, direction, target, width):
    target = Vector(target)
    direction = Vector(direction).normalized()
    data = bpy.data.cameras.new(sc.name)
    obj = bpy.data.objects.new("Camera · " + sc.name, data)
    sc.collection.objects.link(obj)
    obj.location = target + direction * (width * 3)
    obj.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    data.type = "ORTHO"
    data.ortho_scale = width
    data.clip_start, data.clip_end = 0.5, 20000
    sc.camera = obj


def softbox(sc, name, at, target, w, h, energy, colour):
    data = bpy.data.lights.new(name, "AREA")
    data.energy = energy
    data.shape = "RECTANGLE"
    data.size, data.size_y = w, h
    data.color = colour
    o = bpy.data.objects.new(name, data)
    sc.collection.objects.link(o)
    o.location = at
    o.rotation_euler = (Vector(target) - Vector(at)).to_track_quat("-Z", "Y").to_euler()


def stage(sc, size, center, floor=(0.53, 0.56, 0.54), transparent=False):
    sc.world = bpy.data.worlds.new(sc.name + " · studio surround")
    sc.world.use_nodes = True
    bg = sc.world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.76, 0.82, 0.83, 1)
    bg.inputs["Strength"].default_value = 0.30
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 40
    sc.cycles.use_denoising = True
    sc.cycles.adaptive_threshold = 0.045
    sc.cycles.max_bounces = 7
    sc.cycles.transparent_max_bounces = 6
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    sc.render.resolution_x, sc.render.resolution_y = 2400, 1500
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = transparent
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA" if transparent else "RGB"
    sc.render.image_settings.color_depth = "8"
    sc.render.image_settings.compression = 30
    if not transparent:
        mesh = bpy.data.meshes.new("Photo sweep")
        span = size * 40
        mesh.from_pydata(
            [(-span, -span, 0), (span, -span, 0), (span, span, 0), (-span, span, 0)],
            [],
            [(0, 1, 2, 3)],
        )
        plane = bpy.data.objects.new("Studio surface", mesh)
        sc.collection.objects.link(plane)
        plane.location.z = -0.20
        mat = bpy.data.materials.new(sc.name + " · backdrop")
        mat.use_nodes = True
        p = mat.node_tree.nodes.get("Principled BSDF")
        p.inputs["Base Color"].default_value = (*floor, 1)
        p.inputs["Roughness"].default_value = 0.53
        mesh.materials.append(mat)
    c = Vector(center)
    for name, offset, w, h, power, col in [
        (
            "Key · high diffusion",
            (-0.75, -0.65, 1.30),
            1.05,
            1.30,
            10,
            (1, 0.955, 0.88),
        ),
        ("Fill · tall strip", (0.98, -0.22, 0.70), 0.28, 1.48, 5.0, (0.85, 0.93, 1)),
        ("Rim · rear silk", (-0.38, 0.88, 1.0), 1.16, 0.42, 11, (1, 1, 0.98)),
        ("Front · bounce", (0.1, -1.2, 0.42), 1.24, 0.65, 1.8, (0.94, 0.97, 1)),
    ]:
        softbox(
            sc,
            name,
            c + Vector(offset) * size,
            c,
            w * size,
            h * size,
            power * size**2,
            col,
        )


def shoot(name, size, direction, target, floor=None, transparent=False):
    sc = scene_new(name)
    bpy.context.window.scene = sc
    camera(sc, direction, target, size)
    stage(
        sc,
        size,
        target,
        floor if floor is not None else (0.52, 0.55, 0.51),
        transparent,
    )
    return sc


def product_studies(pod, hub_col, cups, explosion):
    kit = shoot(
        "01 · Retrofit kit", 340, (0.31, -1, 0.78), (2, 2, 22), (0.48, 0.52, 0.49)
    )
    p = inst(pod, kit, "Rotary · front", (-67, -30, 0), (0, 0, 16))
    ground_instance(p)
    p2 = inst(pod, kit, "Rotary · companion", (-102, 52, 0), (0, 0, -65))
    ground_instance(p2)
    inst(hub_col, kit, "Motion hub", (37, 39, 0), (0, 0, -5))
    # Cup mouths face the viewer in different orientations.
    c = inst(
        cups["coarse"], kit, "Coarse · axial clearance", (70, -46, 0), (180, 0, 21)
    )
    ground_instance(c)
    small = inst(
        cups["small"], kit, "Small · drive interface", (11, -57, 0), (0, 0, -15)
    )
    ground_instance(small)
    macro = shoot(
        "03 · Rotary actuator", 150, (0.45, -1, 0.43), (0, -27, 40), transparent=True
    )
    p = inst(pod, macro, "Rotary · independent thumbwheel", (0, 0, 0), (52, 0, -6))
    ground_instance(p)
    frame_single(macro, p, 0.11)
    expl = shoot(
        "04 · Rotary assembly",
        231,
        (0.34, -1, 0.54),
        (47, -8, 54),
        (0.10, 0.135, 0.143),
    )
    assembly = inst(
        explosion, expl, "Actuator · separated components", angles=(0, 68, 0)
    )
    ground_instance(assembly)
    frame_single(expl, assembly, 0.14)
    rear = shoot(
        "06 · Hub connections", 170, (-0.83, 1.1, 0.74), (0, 1, 13), (0.32, 0.36, 0.35)
    )
    inst(hub_col, rear, "Motion hub · interface study")
    fittings = shoot(
        "10 · Interchangeable cups",
        290,
        (0.19, -1, 1.12),
        (0, 0, 29),
        (0.46, 0.50, 0.48),
    )
    core = bpy.data.collections.new("Rotary cartridge · exposed output")
    fine = next(group for group in pod.children if group.name.endswith(" | Cup"))
    for group in pod.children:
        if group != fine:
            core.children.link(group)
    # Use the same coarse cup as the installed drive. The loose cuff shows
    # the molded rib profile before a knob compresses it.
    coarse_shell = bpy.data.collections.new("Coarse cup · cuff removed")
    loose_cuff = bpy.data.collections.new("Coarse cuff · free shape")
    for obj in cups["coarse"].all_objects:
        if obj.get("interface_role") == "grip cuff":
            cuff = obj.copy()
            cuff.data = obj.data.copy()
            cuff.data.shape_keys.key_blocks["Seated on nominal peak envelope"].value = 0
            loose_cuff.objects.link(cuff)
        else:
            coarse_shell.objects.link(obj)
    for collection, label, position, rotation in [
        (core, "Exposed cartridge output", (-81, 13, 0), (180, 0, -9)),
        (cups["small"], "Small cup · keyed drive face", (-34, -15, 0), (0, 0, -18)),
        (fine, "Fine cup · keyed drive face", (9, 1, 0), (0, 0, -18)),
        (coarse_shell, "Coarse cup · grip seat", (73, 32, 0), (180, 0, 15)),
        (loose_cuff, "Coarse cup · replaceable cuff", (76, -43, 0), (0, 0, 10)),
    ]:
        ground_instance(inst(collection, fittings, label, position, rotation))
    return kit


def configure_workspace(kit):
    bpy.context.window.scene = kit
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                s = area.spaces.active
                s.clip_end = 20000
                s.region_3d.view_perspective = "CAMERA"
                s.region_3d.view_camera_zoom = 0
                s.overlay.show_overlays = False
                s.shading.color_type = "MATERIAL"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "review" / "TriAct.blend"))
    parser.add_argument("--product-only", action="store_true")
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    import hub
    import pod as rotary

    bpy.ops.wm.read_factory_settings(use_empty=True)
    library = bpy.context.scene
    library.name = "Library · Editable components"
    library.unit_settings.system = "METRIC"
    library.unit_settings.scale_length = 0.001
    hub_col = hub.build_hub()
    pod = rotary.build_pod()
    cups = {k: rotary.build_cup_variant(k) for k in ("coarse", "small")}
    explosion = rotary.build_exploded(pod)
    for col in [pod, hub_col, *cups.values(), explosion]:
        if col.name not in library.collection.children:
            library.collection.children.link(col)
    import interaction

    mechanism = interaction.build_interaction(pod)
    if mechanism.name not in library.collection.children:
        library.collection.children.link(mechanism)
    study = shoot(
        "08 · Manual takeover", 115, (0.30, -1, 0.23), (0, -8, 26), (0.15, 0.19, 0.19)
    )
    inst(mechanism, study, "Cutaway · rotary clutch")
    study.frame_end = 120
    study.frame_set(72)
    study["poster_frame"] = 72
    for f, label in [
        (1, "Powered turn"),
        (31, "Release"),
        (50, "Hand turn"),
        (94, "Engage"),
        (110, "Powered turn"),
    ]:
        study.timeline_markers.new(label, frame=f)
    kit = product_studies(pod, hub_col, cups, explosion)
    if not args.product_only:
        import installed
        import handling

        bpy.context.window.scene = library
        mounted = installed.build_installed(pod, hub_col, cups)
        loader = handling.build_handling()
        if mounted.name not in library.collection.children:
            library.collection.children.link(mounted)
        if loader.name not in library.collection.children:
            library.collection.children.link(loader)
        final_frame = handling.animate_handling(loader, mounted)
        full = shoot(
            "02 · Installed workstation",
            810,
            (0.46, -1, 0.51),
            (-16, -2, 160),
            (0.41, 0.45, 0.44),
        )
        inst(mounted, full, "Gemko study · instrument and actuators")
        inst(loader, full, "Slide exchange module")
        full.frame_end = final_frame
        full.frame_set(1)
        full.render.resolution_x, full.render.resolution_y = 2880, 1800
        close = shoot(
            "05 · Slide exchange",
            390,
            (-0.34, -1, 0.75),
            (-131, -55, 144),
            (0.46, 0.48, 0.45),
        )
        inst(mounted, close, "Gemko · stage")
        inst(loader, close, "Loader · magazine and end effector")
        close.frame_set(1)
        axis = shoot(
            "07 · Installed controls",
            382,
            (0.94, -0.70, 0.41),
            (35, -7, 106),
            (0.37, 0.42, 0.42),
        )
        inst(mounted, axis, "Gemko · control side")
        inst(loader, axis, "Loader · installed")
        axis.frame_set(1)
        reverse = shoot(
            "09 · Rear transmissions",
            525,
            (-0.82, 0.98, 0.59),
            (-2, 18, 158),
            (0.42, 0.46, 0.44),
        )
        inst(mounted, reverse, "Gemko · rear drive and linkages")
        inst(loader, reverse, "Loader · cable and expansion")
        reverse.frame_set(1)
        for s in [full, close, axis, reverse]:
            s.frame_end = final_frame
            s.render.fps = 24
            for f, label in [
                (1, "Stage handoff"),
                (55, "Clear of stand"),
                (90, "Cassette lane"),
                (130, "Deposit slide"),
                (164, "Gripper clear"),
                (292, "Reseated"),
                (312, "Released"),
            ]:
                s.timeline_markers.new(label, frame=f)
    # Keep sources editable in the last scene. Each root lives in its own view
    # layer there, preventing overlapping source assemblies in the viewport.
    for col in list(library.collection.children):
        layer = library.view_layers.new(col.name)
        for child in layer.layer_collection.children:
            child.exclude = child.collection != col
    if len(library.view_layers) > 1:
        library.view_layers.remove(library.view_layers[0])
    surface_finishes()
    configure_workspace(kit)
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(output), compress=True)


if __name__ == "__main__":
    main()
