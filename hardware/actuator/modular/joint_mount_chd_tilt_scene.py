"""Save and reopen the four clocked motor transforms in the complete pickup Blender scene."""

import hashlib
import json
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector
import numpy as np

ROOT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = ROOT / "bearing-loads/tilt-bench"


def read(path):
    return json.loads(path.read_bytes())


def run():
    selection = read(OUT / "selected-arrangement.json")
    fits = read(OUT / "clock-screen.json")
    K = np.array(fits["setting_housing_stiffness_nm_rad"][selection["selection"]])
    bpy.ops.wm.open_mainfile(filepath=str(ROOT / "arm.blend"))
    scene = bpy.context.scene
    scene["simulated_bearing_clock"] = selection["selection"]
    changes = selection["motor_world_changes_mm"]
    for name, delta in changes.items():
        a = np.array(delta)
        a[:3, 3] *= 0.001
        obj = scene.objects[name]
        obj.matrix_world = Matrix(a.tolist()) @ obj.matrix_world
    points = []
    for j, k in zip(selection["joints"], K, strict=True):
        frame = np.array(j["housing_frame_mm"])
        _, axes = np.linalg.eigh(k)
        axis = frame[:3, :2] @ axes[:, 0]
        origin = (frame[:3, 3] + 88.05 * frame[:3, 2]) * 0.001
        marker = bpy.data.objects.new(f'J{j["joint"]} bearing weak axis', None)
        scene.collection.objects.link(marker)
        marker.empty_display_type = "SINGLE_ARROW"
        marker.empty_display_size = 0.07
        marker.location = origin
        marker.rotation_euler = Vector(axis).to_track_quat("Z", "Y").to_euler()
        marker["internal_motor_clock_deg"] = j["internal_clock_change_deg"]
        marker["simulated_stiffness_matrix_nm_rad"] = k.ravel().tolist()
        projected = []
        for p in (origin - 0.055 * axis, origin, origin + 0.055 * axis):
            v = world_to_camera_view(scene, scene.camera, Vector(p))
            projected.append([v.x, 1 - v.y])
        points.append(
            dict(
                joint=j["joint"],
                clock_deg=j["internal_clock_change_deg"],
                weak_axis_world=axis.tolist(),
                image_xy_fraction=projected,
            )
        )
    scene.render.filepath = str(OUT / "selected-arm.png")
    bpy.context.preferences.filepaths.save_version = 0
    dest = OUT / "selected-arm.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    bpy.ops.wm.open_mainfile(filepath=str(dest))
    scene = bpy.context.scene
    poses = read(ROOT / "arm-placement.json")["chd-arm"]
    err = 0.0
    with np.load(ROOT / "arm-mesh.npz") as geom:
        for name, key, t in poses:
            obj = scene.objects[name]
            t = np.array(t)
            if name in changes:
                t = np.array(changes[name]) @ t
            src = geom[key + " vertices"]
            expected = src @ t[:3, :3].T + t[:3, 3]
            a = np.array(obj.matrix_world)
            coords = np.array([v.co[:] for v in obj.data.vertices])
            actual = 1000 * (coords @ a[:3, :3].T + a[:3, 3])
            err = max(err, float(np.linalg.norm(actual - expected, axis=1).max()))
    assert (
        len(poses) == sum(o.type == "MESH" for o in scene.objects) == 231
        and err < 0.001
    )
    (OUT / "blender-readback.json").write_text(
        json.dumps(
            dict(
                selected_blend_sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),
                verified_meshes=len(poses),
                max_vertex_error_mm=err,
                weak_axis_markers=points,
            ),
            indent=2,
        )
        + "\n"
    )
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    run()
