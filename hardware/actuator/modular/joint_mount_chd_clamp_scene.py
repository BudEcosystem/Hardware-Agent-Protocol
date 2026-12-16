"""Installed and service views from the same meshes and stator frames as the STEP."""

import json
from collections import ChainMap
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

CHD = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = CHD / "metrology/dc-bus/terminals/mechanics/post-clamp"
PALETTE = {
    "metal": (0.045, 0.29, 0.27),
    "screw": (0.47, 0.52, 0.55),
    "liner": (0.055, 0.06, 0.07),
    "jacket": (0.85, 0.24, 0.025),
}


def open_scene(name):
    bpy.ops.wm.open_mainfile(filepath=str(CHD / (name + ".blend")))
    scene = bpy.context.scene
    scene.frame_set(1)
    for obj in scene.objects:
        obj.animation_data_clear()
        if obj.data and obj.data.animation_data:
            obj.data.animation_data_clear()
    scene.frame_end = 1
    scene.timeline_markers.clear()
    bpy.context.preferences.filepaths.save_version = 0
    return scene


def clamp(scene, transform, station, mesh):
    placed = {}
    for k in sorted(mesh):
        if not k.endswith(" vertices"):
            continue
        name = k.removesuffix(" vertices")
        coupon = name.startswith("jacket-") and name[-1].isdigit()
        if coupon and int(name[-1]) < station:
            continue
        family = (
            "jacket"
            if coupon
            else next((s for s in ("screw", "liner") if s in name), "metal")
        )
        label = f"J{station} clamp {name}"
        mat = bpy.data.materials.get("Harness " + family)
        if mat is None:
            mat = bpy.data.materials.new("Harness " + family)
            mat.diffuse_color = (*PALETTE[family], 1)
            mat.use_nodes = True
            shader = mat.node_tree.nodes.get("Principled BSDF")
            shader.inputs["Base Color"].default_value = mat.diffuse_color
            shader.inputs["Metallic"].default_value = (
                0.55 if family in ("metal", "screw") else 0
            )
        data = bpy.data.meshes.new(label)
        data.from_pydata((mesh[k] * 0.001).tolist(), [], mesh[name + " faces"].tolist())
        data.materials.append(mat)
        data.update()
        obj = bpy.data.objects.new(label, data)
        scene.collection.objects.link(obj)
        matrix = transform.copy()
        matrix[:3, 3] *= 0.001
        obj.matrix_world = Matrix(matrix.tolist())
        placed[label] = (name, transform)
    return placed


def save_and_check(name, placed, meshes):
    scene = bpy.context.scene
    scene.render.filepath = "//" + name + ".png"
    dest = OUT / (name + ".blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(dest), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(dest))
    scene = bpy.context.scene
    err = 0.0
    for label, (part, target) in placed.items():
        obj = scene.objects[label]
        points = np.array([v.co[:] for v in obj.data.vertices])
        pose = np.array(obj.matrix_world)
        actual = 1000 * (points @ pose[:3, :3].T + pose[:3, 3])
        expected = meshes[part + " vertices"] @ target[:3, :3].T + target[:3, 3]
        err = max(err, np.linalg.norm(actual - expected, axis=1).max())
    assert err < 0.001
    bpy.ops.render.render(write_still=True)
    return dict(checked_meshes=len(placed), maximum_vertex_error_mm=float(err))


def aim(scene, point, offset, width):
    point = Vector(point)
    scene.camera.location = point + Vector(offset)
    scene.camera.rotation_euler = (-Vector(offset)).to_track_quat("-Z", "Y").to_euler()
    scene.camera.data.ortho_scale = width


def run():
    report = {}
    with np.load(OUT / "clamp-mesh.npz") as mesh:
        arm = open_scene("arm")
        placed = {}
        frames = [
            t
            for _, k, t in json.loads((CHD / "arm-placement.json").read_bytes())[
                "chd-arm"
            ]
            if k == "joint/rear-plate"
        ]
        for station, t in enumerate(frames, 1):
            placed.update(clamp(arm, np.array(t, dtype=float), station, mesh))
        assert len(placed) == 58
        report["installed-arm"] = save_and_check("installed-arm", placed, mesh)
        arm = open_scene("arm")
        exploded = json.loads((CHD / "arm-placement.json").read_bytes())[
            "chd-exploded-arm"
        ]
        placed = {}
        station = 0
        for label, key, transform in exploded:
            T = np.array(transform, dtype=float)
            placed[label] = (key, T)
            matrix = T.copy()
            matrix[:3, 3] *= 0.001
            arm.objects[label].matrix_world = Matrix(matrix.tolist())
            if key == "joint/rear-plate":
                station += 1
                placed.update(clamp(arm, T, station, mesh))
        bpy.context.view_layer.update()
        # Frame every placed mesh in the orthographic camera axes.
        corners = np.array(
            [
                (arm.objects[label].matrix_world @ Vector(v))[:]
                for label in placed
                for v in arm.objects[label].bound_box
            ]
        )
        axes = np.array(arm.camera.rotation_euler.to_matrix())
        local = corners @ axes
        lo, hi = local.min(0), local.max(0)
        center = Vector((axes @ (0.5 * (hi + lo))).tolist())
        arm.camera.location = center + Vector(axes[:, 2]) * 4
        arm.camera.data.ortho_scale = 1.08 * max(
            hi[0] - lo[0],
            (hi[1] - lo[1]) * arm.render.resolution_x / arm.render.resolution_y,
        )
        for obj in arm.objects:
            if obj.type == "LIGHT":
                obj.rotation_euler = (
                    (center - obj.location).to_track_quat("-Z", "Y").to_euler()
                )
        with np.load(CHD / "arm-mesh.npz") as structure:
            report["exploded-arm"] = save_and_check(
                "exploded-arm", placed, ChainMap(mesh, structure)
            )
        scene = open_scene("joint")
        placed = clamp(scene, np.eye(4), 1, mesh)
        aim(scene, (0, 0.009, 0.078), (0.28, 0.55, 0.30), 0.235)
        report["installed-joint"] = save_and_check("installed-joint", placed, mesh)
        scene = bpy.context.scene
        for obj in scene.objects:
            if obj.type == "MESH" and obj.name not in placed:
                obj.hide_render = True
                obj.hide_viewport = True
        spread = {}
        for label, (part, _) in placed.items():
            offset = 0.0
            if part.startswith("cover-screw"):
                offset = 78.0
            elif part.startswith("post-screw"):
                offset = 40.0
            elif part == "jacket-cap":
                offset = 49.0
            elif part == "outer-liner":
                offset = 32.0
            elif part == "inner-liner":
                offset = 12.0
            elif part.startswith("jacket-"):
                offset = 21.0
            elif part.startswith("post-cap"):
                offset = -19.0
            T = np.eye(4)
            T[1, 3] = offset
            scene.objects[label].location.y = offset * 0.001
            spread[label] = (part, T)
        aim(scene, (0, 0.079, 0.066), (0.27, 0.31, 0.56), 0.225)
        report["exploded-clamp"] = save_and_check("exploded-clamp", spread, mesh)
    (OUT / "blender-readback.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
