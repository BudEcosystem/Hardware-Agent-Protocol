"""Build and reopen the articulated camera wrist from its CAD and leased optical alignment."""

import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "workcell"), str(ROOT)]
from blender import chain, obj, scene
from camera_cable import AxialCameraCable
from kit import Layout, transform

DEST = ROOT / "generated/camera-wrist"
FILE = DEST / "TriAct-camera-wrist.blend"
NAME = "Camera wrist"
layout = Layout.read(ROOT / "layouts/camera-wrist.json")
cad = json.loads((DEST / "cad-readback.json").read_text())
trial = json.loads(
    (ROOT / "workcell/results/camera-roll/claude-large-offset/roll.json").read_text()
)
op = next(c for c in reversed(trial["calls"]) if c["name"] == "index_camera")
assert (
    trial["assembly"] == layout.identity == cad["assembly"]
    and op["state"] == "completed"
)
angle = op["observation"]["value"][0]


def create(meshes):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = scene(NAME)
    base = obj("Fixture datum")
    flange = chain(NAME, layout, [angle], base)
    axis = s.objects[NAME + " 01 rotary axis"]

    def part(source, name, parent, z):
        bpy.ops.wm.stl_import(filepath=str(meshes / (source + ".stl")))
        ob = bpy.context.selected_objects[0]
        ob.name = name
        ob.parent = parent
        ob.location = (0, 0, z)
        return ob

    part("base", "Anchored base", base, 0)
    part("fixture-key", "Base index key", base, 0)
    part("terminal", "Tool carrier", flange, 0)
    for prefix, parent, z in (("fixed", base, -18), ("turning", flange, 18)):
        for name in (
            "saddle",
            "cap",
            "liner-cap",
            "liner-saddle",
            "closure-1",
            "closure-2",
            "mount-1",
            "mount-2",
        ):
            source = (
                prefix + "-" + name if name.startswith(("closure", "mount")) else name
            )
            part(source, prefix + " " + name, parent, z)
    length = cad["module_span_mm"]
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=96,
        radius=AxialCameraCable.diameter_mm / 2,
        depth=length + 72,
        location=(0, 0, length / 2),
    )
    jacket = bpy.context.object
    jacket.name = "Camera cable envelope"
    mat = bpy.data.materials.new("Camera cable jacket")
    mat.diffuse_color = (0.06, 0.28, 0.65, 1)
    jacket.data.materials.append(mat)
    for name, z, ratio in (
        ("Fixed grip clock", -18, 0.0),
        ("Midspan clock", length / 2, 0.5),
        ("Tool grip clock", length + 18, 1.0),
    ):
        marker = obj(name, base, transform(z=z))
        marker.empty_display_type = "ARROWS"
        marker.empty_display_size = 15
        driver = marker.driver_add("rotation_euler", 2).driver
        var = driver.variables.new()
        var.name = "joint"
        var.type = "SINGLE_PROP"
        var.targets[0].id = axis
        var.targets[0].data_path = "rotation_euler[2]"
        driver.expression = f"joint * {ratio}"
    s["assembly"] = layout.identity
    s["hms_operation"] = op["operation"]["operationId"]
    s["observed_wrist_deg"] = angle
    s["credited_free_mm"] = cad["credited_free_mm"]
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            region = area.spaces.active.region_3d
            region.view_location = (0, 0, length * 0.5)
            region.view_distance = 870
            region.view_rotation = Vector((1, -2, 0.55)).to_track_quat("Z", "Y")
            region.view_perspective = "ORTHO"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(FILE), compress=True)


def verify():
    s = bpy.data.scenes[NAME]
    bpy.context.window.scene = s
    axis = s.objects[NAME + " 01 rotary axis"]
    assert (
        abs(math.degrees(axis.rotation_euler.z) - angle) < 1e-4
        and s["hms_operation"] == op["operation"]["operationId"]
    )
    errors = []
    for q in (angle, -65, 65, 0):
        axis.rotation_euler.z = math.radians(q)
        bpy.context.view_layer.update()
        _, tip = layout.frames([q])
        errors.append(
            float(
                np.abs(np.array(s.objects[NAME + " flange"].matrix_world) - tip).max()
            )
        )
        for name, w in (
            ("Fixed grip clock", 0),
            ("Midspan clock", 0.5),
            ("Tool grip clock", 1),
        ):
            assert (
                abs(math.degrees(s.objects[name].matrix_world.to_euler().z) - q * w)
                < 1e-4
            )
        assert abs(s.objects["turning saddle"].matrix_world.translation.z - 438) < 1e-4
        assert abs(s.objects["fixed saddle"].matrix_world.translation.z + 18) < 1e-4
    points = []
    for ob in s.objects:
        if ob.type == "MESH":
            mat = np.array(ob.matrix_world)
            points.append(
                np.array([v.co for v in ob.data.vertices]) @ mat[:3, :3].T + mat[:3, 3]
            )
    verts = np.vstack(points)
    err = float(
        abs(np.array([verts.min(axis=0), verts.max(axis=0)]) - cad["bounds_mm"]).max()
    )
    assert len(points) == cad["native_solids"] and max(errors) < 0.001 and err < 0.15
    (DEST / "blender-readback.json").write_text(
        json.dumps(
            dict(
                hms_operation=s["hms_operation"],
                as_saved_deg=angle,
                mesh_parts=len(points),
                checked_deg=[angle, -65, 65, 0],
                max_datum_matrix_error=max(errors),
                neutral_step_extent_error_mm=err,
            ),
            indent=2,
        )
        + "\n"
    )


args = sys.argv[sys.argv.index("--") + 1 :]
if args == ["verify"]:
    verify()
else:
    create(Path(args[0]))
