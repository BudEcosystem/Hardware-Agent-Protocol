"""Render the isolated service scene while retaining the entire installed assembly in the same native."""

from pathlib import Path
import bpy
import sys
import hashlib
import json

P = Path(__file__).resolve().parent
scene = bpy.data.scenes["Clutch pickup | bench detail"]
bpy.context.window.scene = scene
scene.frame_set(1)
draft = "--draft" in sys.argv
if draft:
    scene.cycles.samples = 6
    scene.render.resolution_percentage = 45
out = Path("/tmp/clutch-reader/draft.png") if draft else P / "review/First-article.png"
scene.render.filepath = str(out)
bpy.ops.render.render(write_still=True)
if not draft:

    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    (P / "review/render.json").write_text(
        json.dumps(
            {
                "native_sha256": sha(Path(bpy.data.filepath)),
                "camera": scene.camera.name,
                "frame": 1,
                "section_view": scene["display_scope"],
                "resolution": [1400, 960],
                "png_sha256": sha(out),
            },
            indent=2,
        )
        + "\n"
    )
