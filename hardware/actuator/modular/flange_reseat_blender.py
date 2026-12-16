"""Build and reopen the first-article coupon assembly using the STEP-derived meshes."""

import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

folder = Path(sys.argv[sys.argv.index("--") + 1])
dest = Path(__file__).resolve().parent / "generated/flange-coupons/flange-coupons.blend"
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 0.001
scene.unit_settings.length_unit = "MILLIMETERS"
for name in ("receiver", "output", "locator"):
    bpy.ops.wm.stl_import(filepath=str(folder / (name + ".stl")))
    part = bpy.context.selected_objects[0]
    part.name = name
    part.color = {
        "locator": (0.9, 0.55, 0.12, 1),
        "output": (0.34, 0.57, 0.7, 1),
        "receiver": (0.72, 0.78, 0.8, 1),
    }[name]

holder = bpy.data.objects.new("Assembly settings", None)
scene.collection.objects.link(holder)
holder.empty_display_size = 6
receiver = scene.objects["receiver"]
for prop, default, high, target, expression in [
    ("quarter_turn", 0, 3, "rotation_euler", "value*pi/2"),
    ("separation_mm", 14.0, 35.0, "location", "value"),
]:
    holder[prop] = default
    holder.id_properties_ui(prop).update(min=0, max=high)
    driver = receiver.driver_add(target, 2).driver
    var = driver.variables.new()
    var.name = "value"
    var.targets[0].id = holder
    var.targets[0].data_path = f'["{prop}"]'
    driver.expression = expression
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.shading.color_type = "OBJECT"
            space.region_3d.view_distance = 160
            space.region_3d.view_location = Vector((0, 0, 6))
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(dest), compress=True)
bpy.ops.wm.open_mainfile(filepath=str(dest))
ctrl = bpy.data.objects["Assembly settings"]
receiver = bpy.data.objects["receiver"]
assert len([o for o in bpy.context.scene.objects if o.type == "MESH"]) == 3
for index in range(4):
    for gap in (0.0, 14.0):
        ctrl["quarter_turn"], ctrl["separation_mm"] = index, gap
        ctrl.update_tag()
        bpy.context.view_layer.update()
        p = receiver.matrix_world @ Vector((34, 0, 0))
        expected = Vector(
            (
                34 * math.cos(index * math.pi / 2),
                34 * math.sin(index * math.pi / 2),
                gap,
            )
        )
        assert (p - expected).length < 1e-4
print(
    "Verified four receiver indexes and two axial positions after reopening the saved scene."
)
