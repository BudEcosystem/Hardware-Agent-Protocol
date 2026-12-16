"""Render the complete fitted product with the original operator camera."""

import hashlib
import json
from pathlib import Path
import bpy

source = Path(bpy.data.filepath)
scene = bpy.context.scene
assert scene.camera.name == "Cover | operator overview"
assert "AX07 | rear saddle and iris transmission" in bpy.data.collections
assert "AX08 | Beam-selector remote linkage" in bpy.data.collections
assert (
    len([o for o in scene.objects if o.get("cartridge") == "shared rotary drive"]) == 9
)
scene.frame_set(350)
assert scene.render.engine == "CYCLES" and scene.cycles.samples == 64
out = source.with_suffix(".png")
scene.render.filepath = str(out)
bpy.ops.render.render(write_still=True)


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


out.with_name("Operator-render.json").write_text(
    json.dumps(
        dict(
            native_sha256=sha(source),
            image_sha256=sha(out),
            camera=scene.camera.name,
            frame=350,
            resolution=[scene.render.resolution_x, scene.render.resolution_y],
            cycles_samples=scene.cycles.samples,
        ),
        indent=2,
    )
    + "\n"
)
