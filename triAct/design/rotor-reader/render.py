from pathlib import Path
import bpy, hashlib, json

P = Path(__file__).resolve().parent
scene = bpy.data.scenes["Rotor witness | exploded service detail"]
bpy.context.window.scene = scene
scene.render.filepath = str(P / "review/Rotor-reader.png")
bpy.ops.render.render(write_still=True)
stage = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = stage
stage.frame_set(350)
stage.render.resolution_percentage = 70
stage.cycles.samples = 24
stage.render.filepath = str(P / "review/Workstation.png")
bpy.ops.render.render(write_still=True)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


(P / "review/renders.json").write_text(
    json.dumps(
        {
            "native_sha256": sha(Path(bpy.data.filepath)),
            "overview": sha(P / "review/Workstation.png"),
            "detail": sha(P / "review/Rotor-reader.png"),
        },
        indent=2,
    )
    + "\n"
)
