"""Create an individually selectable Blender arm, with four articulated output pivots."""

import csv
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

M = Path(__file__).resolve().parent
sys.path.insert(0, str(M))
from kit import EXITS, Layout, transform
from joint_mount_chd_installed_bom import mount
from joint_mount_chd_middle_render import view, render

BASE = M / "generated/post-mount"
ARM = (
    BASE
    / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp/cable-spans/root/cabinet/guided/roboflex-25469"
)
OUT = ARM / "installed-hardware"


def meters(matrix):
    m = np.asarray(matrix, dtype=float).copy()
    m[:3, 3] /= 1000
    return Matrix(m)


def main():
    audit = json.loads((OUT / "assembly-audit.json").read_bytes())
    with (OUT / "cad-crosswalk.csv").open() as f:
        items = {r["STEP_occurrence"]: r["item"] for r in csv.DictReader(f)}
    bpy.ops.wm.open_mainfile(filepath=str(ARM / "installed-arm.blend"))
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    materials = {
        o.name: o.data.materials[0]
        for o in scene.objects
        if o.type == "MESH" and len(o.data.materials)
    }
    for o in list(scene.objects):
        if o.type == "MESH":
            bpy.data.objects.remove(o, do_unlink=True)

    def collection(name):
        col = bpy.data.collections.new(name)
        scene.collection.children.link(col)
        return col

    rig = collection("Primitive frames")
    plant = collection("Arm parts")
    fixed = collection("Fixed installation")
    cable = collection("Moving cable spans at the enrolled pose")

    def frame(name, parent, local):
        o = bpy.data.objects.new(name, None)
        rig.objects.link(o)
        o.parent = parent
        o.matrix_basis = meters(local)
        o.empty_display_size = 0.018
        o.empty_display_type = "ARROWS"
        return o

    layout = Layout.read(BASE / "layout.json")
    pose = audit["pose_deg"]
    axis = iter(pose)
    frames = {}
    tail = None
    exit_transform = np.eye(4)
    controls = []
    for i, (kind, quarter) in enumerate(layout.modules, 1):
        face = frame(
            f"{i:02} {kind} input",
            tail,
            exit_transform @ transform(roll_z=quarter * 90),
        )
        frames[i, False] = face
        if kind == "joint":
            tail = frame(
                f"J{len(controls) + 1} output angle",
                face,
                EXITS[kind] @ transform(roll_z=next(axis)),
            )
            tail.rotation_mode = "XYZ"
            tail.lock_location = (True, True, True)
            tail.lock_rotation = (True, True, False)
            tail.lock_scale = (True, True, True)
            controls.append(tail)
            exit_transform = np.eye(4)
            frames[i, True] = tail
        else:
            tail = face
            exit_transform = EXITS[kind]
    bpy.context.view_layer.update()
    with np.load(OUT / "parts-mesh.npz") as mesh:
        for name, item in items.items():
            verts = mesh[name + " vertices"] * 0.001
            center = verts.mean(axis=0)
            data = bpy.data.meshes.new(name)
            data.from_pydata(
                (verts - center).tolist(), [], mesh[name + " faces"].tolist()
            )
            data.update()
            o = bpy.data.objects.new(name, data)
            i, moving = mount(name)
            target = (
                plant
                if i
                else (
                    cable
                    if name.startswith(("root-", "middle-")) or name == "wrist"
                    else fixed
                )
            )
            target.objects.link(o)
            o["BOM item"] = item
            family = (
                name
                if name in materials
                else next(
                    (k for k in ("feedthrough", "bend-support") if name.startswith(k)),
                    "structure",
                )
            )
            data.materials.append(materials[family])
            if i:
                o.parent = frames[i, moving]
                o.matrix_basis = o.parent.matrix_world.inverted() @ Matrix.Translation(
                    Vector(center)
                )
            else:
                o.location = center

    # Each benchmark pose starts from the same saved rest arrangement.
    for obj in cable.objects:
        for prop in ("hide_viewport", "hide_render"):
            driver = obj.driver_add(prop).driver
            terms = []
            for k, control in enumerate(controls[:3]):
                var = driver.variables.new()
                var.name = f"angle{k}"
                var.type = "SINGLE_PROP"
                var.targets[0].id = control
                var.targets[0].data_path = "rotation_euler[2]"
                terms.append(f"abs({var.name}-({np.deg2rad(pose[k]):.12f}))>0.00001")
            driver.expression = " or ".join(terms)

    def check(angles):
        for o, q in zip(controls, angles, strict=True):
            o.rotation_euler.z = np.deg2rad(q)
        bpy.context.view_layer.update()
        expected, tcp = layout.frames(angles)
        err = []
        for i, T in enumerate(expected, 1):
            err.append(
                float(
                    np.max(
                        abs(
                            np.array(frames[i, False].matrix_world)
                            - np.array(meters(T))
                        )
                    )
                )
            )
        err.append(
            float(
                np.max(abs(np.array(controls[-1].matrix_world) - np.array(meters(tcp))))
            )
        )
        return max(err)

    for q in (pose, [0] * 4, [-10, 20, -15, 35], pose):
        assert check(q) < 2e-6
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.wm.save_as_mainfile(
        filepath=str(OUT / "installed-arm.blend"), compress=True
    )
    bpy.ops.wm.open_mainfile(filepath=str(OUT / "installed-arm.blend"))
    scene = bpy.context.scene
    layout_frames, bench = layout.frames(pose)
    worst = 0
    all_deltas = []
    with np.load(OUT / "parts-mesh.npz") as mesh:
        for name in items:
            o = scene.objects[name]
            assert o["BOM item"] == items[name]
            xyz = np.empty(len(o.data.vertices) * 3, np.float32)
            o.data.vertices.foreach_get("co", xyz)
            mat = np.array(o.matrix_world)
            world = xyz.reshape(-1, 3) @ mat[:3, :3].T + mat[:3, 3]
            delta = np.linalg.norm(world * 1000 - mesh[name + " vertices"], axis=1)
            worst = max(worst, float(delta.max()))
        # Reopen the saved file and move each axis independently. For each mesh compare the
        # world-space position of three well-separated vertices against independent FK.
        for k in range(4):
            q = list(pose)
            q[k] -= 19
            scene.objects[f"J{k + 1} output angle"].rotation_euler.z = np.deg2rad(q[k])
            bpy.context.view_layer.update()
            new_frames, new_tcp = layout.frames(q)
            maximum = 0
            for name in items:
                i, moving = mount(name)
                o = scene.objects[name]
                orig = np.array(
                    [0, len(o.data.vertices) // 2, len(o.data.vertices) - 1]
                )
                target = mesh[name + " vertices"][orig]
                if i is not None:
                    before = layout_frames[i - 1]
                    after = new_frames[i - 1]
                    if moving:
                        index = (
                            sum(kind == "joint" for kind, _ in layout.modules[:i]) - 1
                        )
                        before = before @ EXITS["joint"] @ transform(roll_z=pose[index])
                        after = after @ EXITS["joint"] @ transform(roll_z=q[index])
                    delta = after @ np.linalg.inv(before)
                    target = target @ delta[:3, :3].T + delta[:3, 3]
                actual = (
                    np.array(
                        [
                            tuple(o.matrix_world @ o.data.vertices[int(j)].co)
                            for j in orig
                        ]
                    )
                    * 1000
                )
                maximum = max(
                    maximum, float(np.linalg.norm(actual - target, axis=1).max())
                )
            for obj in bpy.data.collections[
                "Moving cable spans at the enrolled pose"
            ].objects:
                assert obj.hide_render == (k < 3)
            all_deltas.append(maximum)
            scene.objects[f"J{k + 1} output angle"].rotation_euler.z = np.deg2rad(
                pose[k]
            )
            bpy.context.view_layer.update()
    assert max(worst, *all_deltas) < 0.002
    (OUT / "blender-audit.json").write_text(
        json.dumps(
            dict(
                meshes=len(items),
                primitives=len(layout.modules),
                joint_output_controls=4,
                enrolled_max_vertex_error_mm=worst,
                reposed_max_sampled_vertex_errors_mm=all_deltas,
            ),
            indent=2,
        )
        + "\n"
    )
    render(scene, "installed-arm", OUT)
    target = bench[:3, 3] * 0.001
    offset = bench[:3, :3] @ np.array([0.45, -0.45, 1])
    view(scene, target, offset, 0.175)
    render(scene, "pickup-fasteners", OUT)
    for name in ["Terminal socket", *(f"Pickup M6x12 {i}" for i in range(1, 5))]:
        obj = scene.objects[name]
        m = obj.matrix_world.copy()
        m.translation += Vector(bench[:3, 2]) * (
            0.028 if name == "Terminal socket" else 0.052
        )
        obj.matrix_world = m
    bpy.context.view_layer.update()
    view(
        scene,
        target + bench[:3, 2] * 0.017,
        bench[:3, :3] @ np.array([0.62, -1, 0.69]),
        0.215,
    )
    render(scene, "pickup-exploded", OUT)


if __name__ == "__main__":
    main()
