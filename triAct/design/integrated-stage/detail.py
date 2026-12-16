"""Underside service view, using only a rigid camera change in the complete scene."""

import hashlib
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
scene = bpy.context.scene
scene.frame_set(350)
camera = scene.camera.copy()
camera.data = camera.data.copy()
scene.collection.objects.link(camera)
camera.name = "Stage drives | under-stage inspection"
scene.camera = camera
camera.data.type = "ORTHO"
camera.data.ortho_scale = 152
camera.data.clip_start = 0.5
camera.data.clip_end = 3000
target = Vector((72, -41, 118))
camera.location = Vector((155, -10, 99))
camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
scene.render.resolution_x = 1680
scene.render.resolution_y = 1120
out = HERE / "review/Stage-detail.png"
if "--draft" in sys.argv:
    scene.render.resolution_percentage = 35
    scene.cycles.samples = 6
    out = Path("/tmp/triact-drive-detail-draft.png")
scene.render.filepath = str(out)
bpy.ops.render.render(write_still=True)
if "--draft" not in sys.argv:

    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    out.with_suffix(".json").write_text(
        json.dumps(
            {
                "native_sha256": sha(Path(bpy.data.filepath)),
                "image_sha256": sha(out),
                "frame": 350,
                "operator_view_unchanged": True,
                "target_mm": list(target),
                "eye_mm": list(camera.location),
                "lens_width_mm": camera.data.ortho_scale,
                "samples": scene.cycles.samples,
                "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            },
            indent=2,
        )
        + "\n"
    )
