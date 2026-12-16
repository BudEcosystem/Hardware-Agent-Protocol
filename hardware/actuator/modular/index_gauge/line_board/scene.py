"""Place the two populated terminations in one editable Blender inspection view."""

from pathlib import Path
import sys

import bpy
from mathutils import Vector

root = Path(sys.argv[sys.argv.index("--") + 1])
out = Path(__file__).resolve().parent
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.name = "Field and cabinet termination boards"
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 0.001
colors = {"J1": (0.1, 0.35, 0.16, 1), "PCB": (0.09, 0.22, 0.24, 1)}
for name, x in [("field", 0), ("cabinet", 46)]:
    coll = bpy.data.collections.new(name.title())
    scene.collection.children.link(coll)
    for mesh in sorted((root / name).glob("*.stl")):
        bpy.ops.wm.stl_import(filepath=str(mesh))
        obj = bpy.context.selected_objects[0]
        obj.name = name.title() + " " + mesh.stem
        obj.location.x = x
        obj.color = colors.get(mesh.stem, (0.36, 0.29, 0.25, 1))
        for c in list(obj.users_collection):
            c.objects.unlink(obj)
        coll.objects.link(obj)
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.region_3d.view_rotation = Vector((-0.12, 0.55, -0.88)).to_track_quat(
                "-Z", "Y"
            )
            space.region_3d.view_location = (43, -16, 1)
            space.region_3d.view_distance = 110
            space.shading.color_type = "OBJECT"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(out / "terminations.blend"))
