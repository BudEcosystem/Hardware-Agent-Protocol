"""Reopen the editable spindle and rotate its installed tool against the fixed station geometry."""

from pathlib import Path
import json
import math
import sys
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "workcell"))
from blender import scene, chain, obj
from kit import Layout, transform

meshes = Path(sys.argv[sys.argv.index("--") + 1])
layout = Layout.read(HERE / "spindle.json")
bpy.ops.wm.read_factory_settings(use_empty=True)
s = scene("Industrial rotary indexing bench")
base = obj("Bench datum")
flange = chain("Spindle", layout, [0], base, include_tool_envelope=False)
for path in sorted(meshes.glob("*.stl")):
    bpy.ops.wm.stl_import(filepath=str(path))
    part = bpy.context.selected_objects[0]
    part.name = path.stem
    fixed = path.stem.startswith(("Yoke", "Base", "Fiber"))
    part.parent = base if fixed else flange
    part.color = (0.27, 0.36, 0.39, 1) if fixed else (0.76, 0.57, 0.24, 1)
work = obj("Flag aperture center", flange, transform(*layout.work_point_mm))
work.empty_display_size = 3
axis = next(o for o in s.objects if o.name.endswith("rotary axis"))
motion = json.loads((HERE / "results/proof-motion.json").read_text())
s.render.fps = motion["fps"]
for mark in motion["stops"]:
    s.timeline_markers.new(mark["name"], frame=mark["frame"])
for frame, angle in enumerate(motion["shaft_deg"], 1):
    axis.rotation_euler.z = math.radians(angle)
    axis.keyframe_insert(data_path="rotation_euler", frame=frame)
s.frame_end = len(motion["shaft_deg"])
s.frame_set(1)
s["assembly"] = layout.identity
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.region_3d.view_distance = 520
            area.spaces.active.region_3d.view_location = (60, 20, 95)
            area.spaces.active.shading.color_type = "OBJECT"
# A second editable scene fits the same machined pieces at a 90-degree tool clock.
from mathutils import Matrix

transfer = Layout.read(HERE / "six-axis.json")
receipt = json.loads((HERE / "cad/six-axis-step.json").read_text())
other = scene("Six-axis indexing tool")
other["assembly"] = transfer.identity
wrist = chain(
    "Transfer",
    transfer,
    receipt["pose_deg"],
    obj("Transfer datum"),
    include_tool_envelope=False,
)
installed = obj(
    "Transfer tool clock",
    wrist,
    transform(roll_z=90 * transfer.rigid_tool.clock_quarters),
)
for name in (
    "Flag",
    *[f"{kind}{i}" for kind in ("Screw", "Washer") for i in range(1, 5)],
):
    part = s.objects[name].copy()
    other.collection.objects.link(part)
    part.parent = installed
    part.matrix_parent_inverse = Matrix.Identity(4)
    part.name = "Transfer " + name
obj(
    "Transfer aperture center", installed, transform(*transfer.rigid_tool.work_point_mm)
)
bpy.context.window.scene = s
blank = bpy.data.scenes.get("Scene")
if blank is not None and not len(blank.objects):
    bpy.data.scenes.remove(blank)
dest = HERE / "cad/index-station.blend"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(dest), compress=True)
bpy.ops.wm.open_mainfile(filepath=str(dest))
s = bpy.context.scene
points = {}
for mark in motion["stops"]:
    f = mark["frame"]
    angle = motion["shaft_deg"][f - 1]
    s.frame_set(f)
    tip = s.objects["Flag aperture center"].matrix_world.translation
    expected = layout.frames([angle])[1] @ [*layout.work_point_mm, 1]
    assert (tip - Vector(expected[:3])).length < 0.001
    points[mark["name"]] = list(tip)
other = bpy.data.scenes["Six-axis indexing tool"]
bpy.context.window.scene = other
graph = other.view_layers[0].depsgraph
graph.update()
actual = (
    other.objects["Transfer aperture center"]
    .evaluated_get(graph)
    .matrix_world.translation
)
assert (actual - Vector(receipt["point_mm"])).length < 0.001
(HERE / "cad/blender-readback.json").write_text(
    json.dumps(
        dict(
            objects=len(s.objects),
            points_mm=points,
            transfer_objects=len(other.objects),
            transfer_mm=list(actual),
        ),
        indent=2,
    )
    + "\n"
)
