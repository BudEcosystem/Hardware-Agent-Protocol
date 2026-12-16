"""Create and reopen an editable Blender hierarchy for a generated primitive assembly."""

import json
import sys
from pathlib import Path
import bpy
from mathutils import Matrix
import numpy as np

tmp = Path(sys.argv[-1])
out = tmp / "result"


def load(p):
    return json.loads(p.read_bytes())


frames = load(out / "frames.json")
recipe = load(out / "recipe.json")
scene = load(tmp / "scene.json")
placements = scene["placements"]
parts = dict(np.load(tmp / "mesh.npz", allow_pickle=False))
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.system = "METRIC"


def metric(t):
    m = np.array(t, dtype=float)
    m[:3, 3] /= 1000
    return Matrix(m.tolist())


def empty(name, parent, matrix):
    o = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(o)
    o.empty_display_size = 0.023
    o.empty_display_type = "ARROWS"
    o.parent = parent
    o.matrix_basis = matrix
    return o


root = empty("Arm base", None, Matrix.Identity(4))
parent = root
reference = Matrix.Identity(4)
fixed = []
moving = []
drive = 0
for row in frames["stations"]:
    origin = metric(row["input_mm"])
    stator = empty(
        f"Station {row['station']:02} {row['primitive']}",
        parent,
        reference.inverted() @ origin,
    )
    fixed.append(stator)
    parent = stator
    reference = origin
    if row["primitive"] == "joint":
        angle = np.deg2rad(recipe["pose_deg"][drive])
        drive += 1
        motion = Matrix.Rotation(angle, 4, "Z")
        parent = empty(f"J{drive} rotate local Z", stator, motion)
        parent.rotation_mode = "XYZ"
        parent.lock_location = (True, True, True)
        parent.lock_rotation = (True, True, False)
        parent.lock_scale = (True, True, True)
        reference = origin @ motion
    moving.append(parent)
tcp = empty("Output flange", parent, reference.inverted() @ metric(frames["flange_mm"]))
bpy.context.view_layer.update()
meshdata = {}
for name, key, t in placements:
    if key not in meshdata:
        mesh = bpy.data.meshes.new(key)
        mesh.from_pydata(parts[key + " V"] / 1000.0, [], parts[key + " F"].tolist())
        mesh.update()
        meshdata[key] = mesh
    i = int(name.split("-")[1]) if key.startswith("seam/") else int(name[:2]) - 1
    holder = moving[i] if key in scene["rotating_keys"] else fixed[i]
    ob = bpy.data.objects.new(name, meshdata[key])
    bpy.context.collection.objects.link(ob)
    ob.parent = holder
    ob.matrix_basis = holder.matrix_world.inverted() @ metric(t)
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces.active.region_3d.view_distance = 2.8
        area.spaces.active.region_3d.view_location = (0, 0, 0.5)
        area.spaces.active.shading.color_type = "RANDOM"
        area.spaces.active.overlay.show_floor = False
bpy.context.preferences.filepaths.save_version = 0
blend = str(out / "structure.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend)
bpy.ops.wm.open_mainfile(filepath=blend)


def verify():
    bpy.context.view_layer.update()
    errors = [
        abs(np.array(bpy.data.objects[name].matrix_world) - np.array(metric(t))).max()
        for name, _, t in placements
    ]
    errors.append(
        abs(
            np.array(bpy.data.objects["Output flange"].matrix_world)
            - np.array(metric(frames["flange_mm"]))
        ).max()
    )
    if max(errors) > 3e-5:
        raise ValueError(
            f"Blender assembly differs from CAD placement by {max(errors)}"
        )
    return float(max(errors))


at_rest = verify()
# Exercise each joint on the reopened file. Expected world motion is rotation about the
# station's own +Z axis and origin; upstream parts must retain their reference pose.
worst = 0.0
for axis, row in enumerate(
    (r for r in frames["stations"] if r["primitive"] == "joint"), 1
):
    obj = bpy.data.objects[f"J{axis} rotate local Z"]
    q = obj.rotation_euler.z
    delta = 0.037
    obj.rotation_euler.z = q + delta
    bpy.context.view_layer.update()
    origin = metric(row["input_mm"])
    spin = origin @ Matrix.Rotation(delta, 4, "Z") @ origin.inverted()
    for name, key, t in placements:
        station = (
            int(name.split("-")[1]) + 1 if key.startswith("seam/") else int(name[:2])
        )
        follows = station > row["station"] or (
            station == row["station"] and key in scene["rotating_keys"]
        )
        expected = (spin @ metric(t)) if follows else metric(t)
        worst = max(
            worst,
            float(
                np.max(
                    np.abs(
                        np.array(bpy.data.objects[name].matrix_world)
                        - np.array(expected)
                    )
                )
            ),
        )
    expected = spin @ metric(frames["flange_mm"])
    worst = max(
        worst,
        float(
            abs(
                np.array(bpy.data.objects["Output flange"].matrix_world)
                - np.array(expected)
            ).max()
        ),
    )
    obj.rotation_euler.z = q
    verify()
if worst > 3e-5:
    raise ValueError(f"Reopened rig articulation differs by {worst}")
(out / "rig-readback.json").write_text(
    json.dumps(
        dict(
            mesh_objects=len(placements),
            joints_checked=drive,
            rest_matrix_max_error=at_rest,
            articulation_matrix_max_error=worst,
        ),
        indent=2,
    )
    + "\n"
)
