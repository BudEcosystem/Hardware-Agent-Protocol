"""Render the reopened six-axis DC harness fit model in the registered microscope scene."""

import argparse
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent / "generated/post-mount/chd-25"
OUT = ROOT / "power-dress"
STEM = "six-axis-power-dress-fit"


def meshes(target):
    from joint_mount_chd_installed_fasteners import parts

    scene = parts(OUT / (STEM + ".step"))
    arrays = {}
    for name, (solid, _) in scene.items():
        if (
            name.startswith("CAN-")
            or "-bank" in name
            or (name.startswith("P") and "-J" in name)
        ):
            vertices, faces = solid.tessellate(0.12, 0.25)
            arrays[name + "_v"] = np.asarray([p.toTuple() for p in vertices])
            arrays[name + "_f"] = np.asarray(faces)
    assert len(arrays) == (376 if STEM == "six-axis-dc-can" else 222)
    np.savez_compressed(target, **arrays)


def render(target):
    import bpy
    from mathutils import Vector

    scene_path = ROOT / "pickup/four-knob-mission/six-axis-seated-focus.blend"
    bpy.ops.wm.open_mainfile(filepath=str(scene_path))
    scene = bpy.context.scene
    colors = [
        (0.1, 0.45, 0.65),
        (0.1, 0.52, 0.58),
        (0.13, 0.55, 0.29),
        (0.8, 0.30, 0.1),
        (0.68, 0.17, 0.26),
        (0.42, 0.25, 0.75),
    ]
    materials = []
    for i, c in enumerate(colors):
        mat = bpy.data.materials.new("Power feed " + str(i + 1))
        mat.diffuse_color = (*c, 1)
        materials.append(mat)
    metal = bpy.data.materials.new("Stator cable clamp")
    metal.diffuse_color = (0.36, 0.42, 0.44, 1)
    can = bpy.data.materials.new("CAN cable")
    can.diffuse_color = (0.02, 0.68, 0.90, 1)
    with np.load(target) as data:
        for key in data.files:
            if not key.endswith("_v"):
                continue
            name = key[:-2]
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata(
                (0.001 * data[key]).tolist(), [], data[name + "_f"].tolist()
            )
            mesh.update()
            cable = name.startswith("P")
            mesh.materials.append(
                materials[int(name[1]) - 1]
                if cable
                else can
                if name.startswith("CAN-span-")
                else metal
            )
            obj = bpy.data.objects.new(name, mesh)
            scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    objects = [o for o in scene.objects if o.type == "MESH"]
    assert len(objects) == (558 if STEM == "six-axis-dc-can" else 481)
    points = np.array(
        [tuple(o.matrix_world @ Vector(p)) for o in objects for p in o.bound_box]
    )
    view = Vector((-1.35, 1.1, 0.58)).normalized()
    right = Vector((0, 0, 1)).cross(view).normalized()
    up = view.cross(right).normalized()
    axes = np.array([tuple(right), tuple(up), tuple(view)])
    local = points @ axes.T
    lo = local.min(0)
    hi = local.max(0)
    center = Vector(axes.T @ ((lo + hi) / 2))
    cam = scene.camera
    cam.location = center + 2.8 * view
    cam.rotation_euler = (-view).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 1000
    cam.data.ortho_scale = 1.11 * max(hi[0] - lo[0], (hi[1] - lo[1]) * 1.1)
    scene.render.filepath = "//" + STEM + ".png"
    bpy.context.preferences.filepaths.save_version = 0
    file = OUT / (STEM + ".blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(file))
    bpy.ops.wm.open_mainfile(filepath=str(file))
    assert len([o for o in bpy.context.scene.objects if o.type == "MESH"]) == (
        558 if STEM == "six-axis-dc-can" else 481
    )
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("mesh_file", type=Path)
    cmd.add_argument("--render", action="store_true")
    cmd.add_argument(
        "--rounded",
        action="store_true",
        help="open the revised rounded harness assembly",
    )
    cmd.add_argument(
        "--can", action="store_true", help="render the combined DC and CAN harness"
    )
    p = cmd.parse_args(args)
    if p.rounded:
        OUT = OUT / "rounded-routes"
        STEM = "installed-selection-fit"
    if p.can:
        OUT = ROOT / "power-dress/can-grip-trial/motion-selected"
        STEM = "six-axis-dc-can"
    (render if p.render else meshes)(p.mesh_file)
