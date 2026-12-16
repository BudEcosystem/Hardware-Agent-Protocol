"""Create the editable pickup structure and check its reopened component positions."""

import json
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector
import numpy as np


def build(out, filename="pickup-structure.blend"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    poses = json.loads((out / "placement.json").read_text())
    groups = {}
    meshes = {}
    colors = {
        "Machined": (0.48, 0.64, 0.71),
        "Motor": (0.15, 0.23, 0.28),
        "Output": (0.73, 0.46, 0.15),
        "Fasteners": (0.37, 0.42, 0.47),
    }
    mats = {}
    for k, rgb in colors.items():
        m = bpy.data.materials.new(k)
        m.diffuse_color = (*rgb, 1)
        mats[k] = m
    with np.load(out / "mesh.npz") as data:
        for name, source, mm in poses:
            group = name.split("-")[0:2]
            key = " ".join(group)
            if key not in groups:
                groups[key] = bpy.data.collections.new(key)
                scene.collection.children.link(groups[key])
            if source not in meshes:
                mesh = bpy.data.meshes.new(source)
                mesh.from_pydata(
                    (data[source + " vertices"] * 0.001).tolist(),
                    [],
                    data[source + " faces"].tolist(),
                )
                mesh.update()
                kind = (
                    "Motor"
                    if "drive-" in source
                    else "Output"
                    if source.endswith("adapter")
                    else "Fasteners"
                    if any(k in source for k in ("washer", "screw", "key", "post"))
                    else "Machined"
                )
                mesh.materials.append(mats[kind])
                meshes[source] = mesh
            obj = bpy.data.objects.new(name, meshes[source])
            groups[key].objects.link(obj)
            t = np.array(mm)
            t[:3, 3] *= 0.001
            obj.matrix_world = Matrix(t.tolist())
    positions = np.array([pose[2] for pose in poses])[:, :3, 3] * 0.001
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            v = area.spaces.active
            v.shading.color_type = "MATERIAL"
            v.region_3d.view_distance = max(
                0.25, 2.4 * np.max(np.ptp(positions, axis=0))
            )
            v.region_3d.view_location = (positions.min(0) + positions.max(0)) / 2
            v.region_3d.view_rotation = Vector((-0.65, 1, -0.55)).to_track_quat(
                "-Z", "Y"
            )
    f = out / filename
    bpy.ops.wm.save_as_mainfile(filepath=str(f.resolve()))
    bpy.ops.wm.open_mainfile(filepath=str(f.resolve()))
    error = 0.0
    with np.load(out / "mesh.npz") as data:
        for name, source, mm in poses:
            obj = bpy.context.scene.objects[name]
            vertices = np.array([list(v.co) for v in obj.data.vertices])
            transform = np.array(obj.matrix_world)
            actual = (vertices @ transform[:3, :3].T + transform[:3, 3]) * 1000
            canonical = np.asarray(mm)
            expected = (
                data[source + " vertices"] @ canonical[:3, :3].T + canonical[:3, 3]
            )
            error = max(error, np.linalg.norm(actual - expected, axis=1).max())
    if error > 0.001 or len(bpy.context.scene.objects) != len(poses):
        raise ValueError("Blender differs from CAD")
    (out / "blender-readback.json").write_text(
        json.dumps(dict(components=len(poses), max_vertex_error_mm=error), indent=2)
        + "\n"
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--filename", default="pickup-structure.blend")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    build(args.folder, args.filename)
