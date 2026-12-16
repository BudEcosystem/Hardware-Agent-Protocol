"""Accessory detail using the reopened kit meshes, the stage and one installed slide."""

from pathlib import Path
import bpy
from mathutils import Vector

P = Path(__file__).resolve().parent
s = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = s
s.frame_set(1860)
# For the standalone detail, retain the four actual host reference parts from
# the donor with the recessed jaws and slide. The complete native remains intact.
for o in bpy.data.objects:
    if o.type not in ("MESH", "CURVE", "FONT"):
        continue
    if not o.get("dock_group") and not o.name.startswith(
        (
            "Mechanical stage • monolithic plate",
            "Stage X vernier",
            "Stage Y carriage",
            "Vernier graduation",
            "Slide register •",
            "Stage register •",
        )
    ):
        o.hide_render = True
cam = bpy.data.cameras.new("Detail camera")
ob = bpy.data.objects.new("Detail camera", cam)
s.collection.objects.link(ob)
ob.location = (-163, -116, 264)
target = Vector((-60.0, 12.0, 177.0))
ob.rotation_euler = (target - ob.location).to_track_quat("-Z", "Y").to_euler()
cam.type = "ORTHO"
cam.ortho_scale = 164
cam.clip_end = 3000
s.camera = ob
s.render.engine = "BLENDER_WORKBENCH"
s.display.shading.light = "STUDIO"
s.display.shading.color_type = "MATERIAL"
s.display.shading.show_shadows = True
s.display.shading.show_cavity = True
s.display.shading.cavity_type = "WORLD"
s.display.shading.cavity_ridge_factor = 1.25
s.display.shading.cavity_valley_factor = 1.26
s.display.shading.background_type = "WORLD"
s.world.color = (0.105, 0.115, 0.12)
s.render.film_transparent = False
s.display.render_aa = "16"
s.render.resolution_x = 1250
s.render.resolution_y = 850
s.render.resolution_percentage = 100
s.render.image_settings.file_format = "PNG"
s.render.filepath = str(P / "review/Dock-detail.png")
bpy.ops.render.render(write_still=True)
