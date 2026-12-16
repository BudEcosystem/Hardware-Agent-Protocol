"""Export and independently reopen the STEP and editable Blender pose reached in the 10 N HMS trial."""

import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from kit import Layout, transform

OUT = ROOT / "generated"
STEP = OUT / "six-axis-loaded.step"
BLEND = OUT / "TriAct-six-axis-loaded.blend"
LABEL = "Loaded six-axis"
layout = Layout.read(ROOT / "layouts/six-axis.json")
receipt = json.loads((OUT / "static-tool-loads.json").read_text())["selected_trip"][
    "loaded_mcp"
]
if "--guided" in sys.argv:
    OUT = OUT / "guided-elbow"
    STEP = OUT / "six-axis-loaded.step"
    BLEND = OUT / "six-axis-camera.blend"
    LABEL = "Guided camera arm"
    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-360.json")
    receipt = json.loads((OUT / "motion.json").read_text())["360"]["hms"]
if "--camera-head" in sys.argv and "--optical" not in sys.argv:
    OUT = ROOT / "generated/camera-head/loaded"
    OUT.mkdir(exist_ok=True)
    STEP = OUT / "six-axis.step"
    BLEND = OUT / "six-axis.blend"
    LABEL = "Ace camera loaded arm"
    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-360-ace.json")
    receipt = json.loads((OUT.parent / "compact-motion.json").read_text())["hms"]
if "--optical" in sys.argv:
    OUT = ROOT / "generated/guided-elbow/optical"
    OUT.mkdir(exist_ok=True)
    STEP = OUT / "six-axis-camera.step"
    BLEND = OUT / "six-axis-camera.blend"
    LABEL = "Two-link guided camera arm"
    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-180-2link.json")
    if "--camera-head" in sys.argv:
        OUT = ROOT / "generated/camera-head/optical"
        OUT.mkdir(exist_ok=True)
        STEP, BLEND = OUT / "six-axis.step", OUT / "six-axis.blend"
        LABEL = "Two-link Ace camera"
        layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-180-2link-ace.json")
    trial = json.loads(
        (ROOT / "workcell/results" / ("camera-head/live-ace" if layout.head else "guided-camera/claude-two-links") / "roll.json").read_text()
    )
    move = [row for row in trial["calls"] if row["name"] == "index_camera"][-1]
    receipt = dict(
        assembly=trial["assembly"],
        operation=move["operation"],
        observed_deg=move["observation"]["value"],
    )
assert (
    receipt["assembly"] == layout.identity
    and receipt["operation"]["state"] == "completed"
)
pose = receipt["observed_deg"]


def step():
    from cad import (
        AL,
        STEEL,
        EXITS,
        clock_pin,
        elbow,
        export_layout,
        joint,
        link,
        location,
    )
    import cadquery as cq

    parts = {"joint": joint(), "elbow": {"elbow": (elbow(), AL)}}
    if any(k == "link" for k, _ in layout.modules):
        parts["link"] = {"link": (link(), AL)}
    for k, items in parts.items():
        items[k + "-key"] = clock_pin().moved(location(EXITS[k])), STEEL
    export_layout(layout, parts, pose, STEP)
    shape = cq.importers.importStep(str(STEP)).val()
    box = shape.BoundingBox()
    bounds = [[box.xmin, box.ymin, box.zmin], [box.xmax, box.ymax, box.zmax]]
    solids = len(shape.Solids())
    expected = (
        146 + 3 * sum(k == "link" for k, _ in layout.modules)
        if layout.guided_camera_deg_per_m
        else 64
    )
    if layout.head:
        expected += len(layout.head["new_parts"])
    assert solids == expected and shape.isValid()
    return dict(solids=solids, bounds_mm=bounds)


def blender(create):
    import bpy
    from mathutils import Vector

    sys.path.insert(0, str(ROOT / "workcell"))
    from blender import chain, obj, scene

    if create:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        s = scene(LABEL)
        flange = chain(LABEL, layout, pose, obj("Base"))
        if layout.head:
            sensor = obj("Photosensitive plane center",flange,transform(z=layout.head["sensor_z_mm"]))
            sensor.empty_display_size = 8
        if "force_n" in receipt:
            p = obj("Applied load point", flange, transform(*layout.work_point_mm))
            arrow = obj("10 N world force")
            arrow.empty_display_type = "SINGLE_ARROW"
            arrow.empty_display_size = 95
            arrow.rotation_euler = (
                Vector(receipt["force_n"]).to_track_quat("Z", "Y").to_euler()
            )
            arrow.constraints.new("COPY_LOCATION").target = p
            arrow["force_world_n"] = receipt["force_n"]
        s["assembly"] = layout.identity
        s["hms_operation"] = receipt["operation"]["operationId"]
        s["measured_joint_angles_deg"] = pose
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_location = (50, 190, 420)
                area.spaces.active.region_3d.view_distance = 1550
                area.spaces.active.clip_end = 10000
        s.unit_settings.scale_length = 0.001
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(BLEND), compress=True)
        return
    s = bpy.data.scenes[LABEL]
    bpy.context.window.scene = s
    bpy.context.view_layer.update()
    assert (
        s["assembly"] == layout.identity
        and s["hms_operation"] == receipt["operation"]["operationId"]
    )
    frames, tip = layout.frames(pose)
    errors = [
        np.abs(np.array(s.objects[f"{LABEL} {i:02d} input"].matrix_world) - frame).max()
        for i, frame in enumerate(frames, 1)
    ]
    errors.append(
        np.abs(np.array(s.objects[LABEL + " flange"].matrix_world) - tip).max()
    )
    if layout.head:
        errors.append(np.abs(np.array(s.objects["Photosensitive plane center"].matrix_world) - tip @ transform(z=layout.head["sensor_z_mm"])).max())
    assert max(errors) < 0.001 and abs(s.unit_settings.scale_length - 0.001) < 1e-9
    load_data = {}
    if "force_n" in receipt:
        arrow = s.objects["10 N world force"]
        load_point = np.array(arrow.matrix_world.translation)
        load_error = np.linalg.norm(
            load_point - receipt["measured_rigid_load_point_mm"]
        )
        assert load_error < 0.001 and np.allclose(
            np.array(arrow.matrix_world)[:3, 2] * 10, receipt["force_n"], atol=1e-4
        )
        load_data = dict(
            load_point_mm=load_point.tolist(),
            force_world_n=receipt["force_n"],
            load_point_error_vs_hms_mm=float(load_error),
        )
    points = []
    for ob in s.objects:
        if ob.type == "MESH":
            xyz = np.array([v.co for v in ob.data.vertices])
            mat = np.array(ob.matrix_world)
            points.append(xyz @ mat[:3, :3].T + mat[:3, 3])
    vertices = np.vstack(points)
    cad = json.loads((OUT / "loaded-step-readback.json").read_text())
    bounds = np.array([vertices.min(axis=0), vertices.max(axis=0)])
    envelope_error = float(np.abs(bounds - np.array(cad["bounds_mm"])).max())
    assert envelope_error < 0.25 and len(points) == cad["solids"]
    report = dict(
        operation=s["hms_operation"],
        assembly=layout.identity,
        mesh_parts=len(points),
        joint_angles_deg=pose,
        **load_data,
        max_datum_matrix_error=float(max(errors)),
        max_mesh_vs_step_extent_error_mm=envelope_error,
    )
    (OUT / "loaded-blender-readback.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )


if __name__ == "__main__":
    if "--step" in sys.argv:
        (OUT / "loaded-step-readback.json").write_text(
            json.dumps(step(), indent=2) + "\n"
        )
    else:
        blender("verify" not in sys.argv)
