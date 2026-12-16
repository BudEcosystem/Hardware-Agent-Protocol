"""Render the routed distal power lead on the enrolled focus-pose arm."""

from pathlib import Path
import math
import bpy
import numpy as np
from mathutils import Matrix, Vector

CLAMP = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
)
OUT = CLAMP / "cable-spans"


def run():
    bpy.ops.wm.open_mainfile(filepath=str(CLAMP / "installed-arm.blend"))
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    for obj in scene.objects:
        if obj.name.startswith("J4 clamp "):
            obj.matrix_world = obj.matrix_world @ Matrix.Rotation(
                math.radians(180), 4, "Z"
            )
        if obj.name in ("J3 clamp jacket-4", "J4 clamp jacket-4"):
            # Trim the two local cylindrical witnesses at the mating face of the new span.
            for vertex in obj.data.vertices:
                if obj.name.startswith("J3"):
                    vertex.co.z = min(vertex.co.z, 0.075)
                else:
                    vertex.co.z = max(vertex.co.z, 0.057)
    mesh = bpy.data.meshes.new("361.38 mm power lead")
    with np.load(OUT / "distal-mesh.npz") as archive:
        vertices = archive["vertices"]
        mesh.from_pydata((vertices * 0.001).tolist(), [], archive["faces"].tolist())
    mesh.update()
    obj = bpy.data.objects.new("J3 to J4 candidate power lead", mesh)
    scene.collection.objects.link(obj)
    mat = bpy.data.materials.new("Distal power jacket")
    mat.diffuse_color = (1, 0.25, 0.025, 1)
    mat.use_nodes = True
    mat.node_tree.nodes.get("Principled BSDF").inputs[
        "Base Color"
    ].default_value = mat.diffuse_color
    mesh.materials.append(mat)
    scene.render.filepath = "//distal-routing-arm.png"
    blend = OUT / "distal-routing-arm.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    data = bpy.context.scene.objects["J3 to J4 candidate power lead"].data
    np.testing.assert_allclose(
        np.array([v.co[:] for v in data.vertices]) * 1000, vertices, atol=0.0001
    )
    bpy.ops.render.render(write_still=True)
    scene = bpy.context.scene
    target = Vector((0.035, 0.59, 0.32))
    offset = Vector((-0.82, 0.14, 0.30))
    scene.camera.location = target + offset
    scene.camera.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
    scene.camera.data.ortho_scale = 0.50
    scene.render.filepath = str(OUT / "distal-routing-detail.png")
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    run()
