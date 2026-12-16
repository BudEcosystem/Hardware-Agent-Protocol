"""Render the exported native arm geometry and the two stand heights."""

from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector

P = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
)
D = P / "cable-spans/middle"


def build(tag, directory=D):
    bpy.ops.wm.open_mainfile(filepath=str(P / "installed-arm.blend"))
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type == "MESH":
            bpy.data.objects.remove(obj, do_unlink=True)
    colors = {
        "root-2": (0.27, 0.65, 0.15),
        "root-3": (1, 0.22, 0.025),
        "root-4": (0.025, 0.34, 0.83),
        "structure": (0.34, 0.50, 0.52),
        "middle-3": (1, 0.22, 0.025),
        "middle-4": (0.025, 0.34, 0.83),
        "wrist": (0.025, 0.34, 0.83),
        "feed-1": (0.73, 0.10, 0.14),
        "feed-2": (0.27, 0.65, 0.15),
        "feed-3": (1, 0.22, 0.025),
        "feed-4": (0.025, 0.34, 0.83),
        "feedthrough": (0.35, 0.38, 0.46),
        "bend-support": (0.75, 0.56, 0.22),
        "stand": (0.44, 0.17, 0.61),
    }
    with np.load(directory / (tag + "-mesh.npz")) as meshes:
        for name, color in colors.items():
            if name + " vertices" not in meshes:
                continue
            data = bpy.data.meshes.new(name)
            data.from_pydata(
                (meshes[name + " vertices"] * 0.001).tolist(),
                [],
                meshes[name + " faces"].tolist(),
            )
            data.update()
            obj = bpy.data.objects.new(name, data)
            scene.collection.objects.link(obj)
            mat = bpy.data.materials.new(name)
            mat.diffuse_color = (*color, 1)
            mat.use_nodes = True
            shader = mat.node_tree.nodes.get("Principled BSDF")
            shader.inputs["Base Color"].default_value = mat.diffuse_color
            shader.inputs["Metallic"].default_value = (
                0.42 if name == "structure" else 0.08
            )
            shader.inputs["Roughness"].default_value = 0.4
            data.materials.append(mat)
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 900
    scene.render.resolution_percentage = 100
    return scene


def view(scene, target, offset, width):
    delta = Vector(offset)
    scene.camera.location = Vector(target) + delta
    scene.camera.rotation_euler = (-delta).to_track_quat("-Z", "Y").to_euler()
    scene.camera.data.ortho_scale = width


def render(scene, name, directory=D):
    scene.render.filepath = str(directory / (name + ".png"))
    bpy.ops.render.render(write_still=True)


def run():
    scene = build("routed-arm")
    view(scene, (0.04, 0.36, 0.30), (-1, -0.26, 0.39), 1.05)
    bpy.ops.wm.save_as_mainfile(filepath=str(D / "routed-arm.blend"), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(D / "routed-arm.blend"))
    scene = bpy.context.scene
    render(scene, "routed-arm")
    view(scene, (0.03, 0.34, 0.47), (-1, -0.30, 0.48), 0.61)
    render(scene, "middle-detail")
    scene = build("stand-witness")
    view(scene, (0.015, 0.32, 0.46), (-1, -0.22, 0.36), 0.54)
    render(scene, "raised-stand")
    scene.objects["stand"].scale.z = 350 / 575
    render(scene, "lowered-stand")


if __name__ == "__main__":
    run()
