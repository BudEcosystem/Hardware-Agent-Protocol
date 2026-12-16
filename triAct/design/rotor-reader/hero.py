"""Produce the two true rendered operator/rack views from the single reopened combined native."""

from pathlib import Path
import hashlib, json
import bpy

P = Path(__file__).resolve().parent
s = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = s
s.frame_set(350)
s.render.filepath = str(P / "review/Complete-workstation.png")
bpy.ops.render.render(write_still=True)
s.camera = bpy.data.objects["Complete installation | rear harness"]
s.render.resolution_x = 1600
s.render.resolution_y = 1056
s.cycles.samples = 28
s.render.filepath = str(P / "review/Rack-and-readers.png")
bpy.ops.render.render(write_still=True)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


(P / "review/complete-renders.json").write_text(
    json.dumps(
        {
            "native_sha256": sha(Path(bpy.data.filepath)),
            "outputs": {
                p: sha(P / "review" / p)
                for p in ("Complete-workstation.png", "Rack-and-readers.png")
            },
        },
        indent=2,
    )
    + "\n"
)
