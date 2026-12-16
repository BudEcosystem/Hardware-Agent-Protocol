"""Render the two installed stage sources from the existing operator and rear cameras."""

from pathlib import Path
import hashlib, json
import bpy

P = Path(__file__).resolve().parent
s = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = s
s.frame_set(350)
s.camera = bpy.data.objects["Complete installation | operator"]
s.render.resolution_x = 2000
s.render.resolution_y = 1320
s.render.resolution_percentage = 100
s.cycles.samples = 40


def render(file):
    s.render.filepath = str(P / "review" / file)
    bpy.ops.render.render(write_still=True)
    return hashlib.sha256(Path(s.render.filepath).read_bytes()).hexdigest()


photos = {"Stage-pair-workstation.png": render("Stage-pair-workstation.png")}
s.camera = bpy.data.objects["Complete installation | rear harness"]
s.render.resolution_x = 1600
s.render.resolution_y = 1056
s.cycles.samples = 28
photos["Stage-pair-rack.png"] = render("Stage-pair-rack.png")
(P / "review/renders.json").write_text(
    json.dumps(
        dict(
            native_sha256=hashlib.sha256(
                Path(bpy.data.filepath).read_bytes()
            ).hexdigest(),
            operator_size=[2000, 1320],
            rack_size=[1600, 1056],
            outputs=photos,
        ),
        indent=2,
    )
    + "\n"
)
