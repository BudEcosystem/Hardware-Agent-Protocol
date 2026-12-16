"""Build the editable two-size reader fixture scene from the manufacturing STEPs."""

from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory

import numpy as np


def export_scene(folder, blender):
    import cadquery as cq

    with TemporaryDirectory() as tmp:
        mesh_file = Path(tmp) / "mesh.npz"
        arrays = {}
        for case in ("small", "focus"):
            for shape, label, loc, _ in cq.Assembly.load(
                str(folder / f"{case}-dial-assembly.step")
            ):
                key = case + "_" + label.rsplit("/", 1)[-1]
                vertices, faces = shape.moved(loc).tessellate(0.025, 0.12)
                arrays[key + "_v"] = np.array([v.toTuple() for v in vertices])
                arrays[key + "_f"] = np.array(faces)
        np.savez(mesh_file, **arrays)
        subprocess.run(
            [
                blender,
                "-b",
                "-t",
                "3",
                "-P",
                __file__,
                "--",
                str(mesh_file),
                str(folder),
            ],
            check=True,
        )


def draw(mesh_file, folder):
    import bpy
    from mathutils import Vector
    import math

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.length_unit = "MILLIMETERS"
    with np.load(mesh_file) as data:
        for case, offset in (("small", -0.034), ("focus", 0.034)):
            cl = bpy.data.collections.new(case + " dial fixture")
            sc.collection.children.link(cl)
            pivot = bpy.data.objects.new(case + " dial rotation", None)
            cl.objects.link(pivot)
            pivot.location.x = offset
            for arr in sorted(
                k for k in data if k.startswith(case + "_") and k.endswith("_v")
            ):
                key = arr[:-2]
                label = key[len(case) + 1 :]
                mesh = bpy.data.meshes.new(key)
                mesh.from_pydata(
                    (data[arr] / 1000).tolist(), [], data[key + "_f"].tolist()
                )
                mesh.update()
                obj = bpy.data.objects.new(label, mesh)
                cl.objects.link(obj)
                rotary = label in (
                    "spindle",
                    "magnet",
                    "packing-shim",
                    "target-cover",
                    "retaining-pin",
                    "terminal-cup",
                    "liner-envelope",
                ) or label.startswith("cover-screw")
                if rotary:
                    obj.parent = pivot
                else:
                    obj.location.x = offset
                color = (
                    (0.33, 0.50, 0.54)
                    if label in ("bridge", "base", "keeper")
                    else (0.16, 0.42, 0.23)
                    if label == "pcb"
                    else (0.80, 0.55, 0.29)
                    if label == "spindle"
                    else (0.16, 0.18, 0.20)
                    if label in ("U1", "U2", "liner-envelope")
                    else (0.63, 0.67, 0.69)
                )
                obj.color = (*color, 1)
            for frame, deg in ((1, 0), (35, 65), (70, -65), (105, 0)):
                pivot.rotation_euler.z = math.radians(deg)
                pivot.keyframe_insert(data_path="rotation_euler", frame=frame)
    sc.frame_end = 105
    sc.frame_set(1)
    camera = bpy.data.cameras.new("Fixture overview")
    obj = bpy.data.objects.new("Fixture overview", camera)
    sc.collection.objects.link(obj)
    obj.location = (0.087, -0.215, 0.095)
    obj.rotation_euler = (
        (Vector((0, 0, 0.018)) - obj.location).to_track_quat("-Z", "Y").to_euler()
    )
    camera.type = "ORTHO"
    camera.ortho_scale = 0.153
    camera.clip_start = 0.001
    sc.camera = obj
    sc.render.engine = "BLENDER_WORKBENCH"
    shade = sc.display.shading
    shade.light = "STUDIO"
    shade.color_type = "OBJECT"
    shade.show_cavity = True
    shade.cavity_type = "WORLD"
    shade.show_shadows = True
    shade.background_type = "WORLD"
    sc.world = bpy.data.worlds.new("Light background")
    sc.world.color = (0.85, 0.88, 0.88)
    sc.render.resolution_x = 1250
    sc.render.resolution_y = 640
    sc.render.resolution_percentage = 100
    sc.render.filepath = "//dial-fixtures.png"
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.region_3d.view_perspective = "CAMERA"
            area.spaces.active.clip_start = 0.0001
            area.spaces.active.shading.color_type = "OBJECT"
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "dial-fixtures.blend"))
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    if "--" in sys.argv:
        args = sys.argv[sys.argv.index("--") + 1 :]
        draw(Path(args[0]), Path(args[1]))
    else:
        from chd_reader_target_cad import OUT

        export_scene(OUT, sys.argv[1])
