"""Extract collision geometry and actual branch centre lines from each evaluated workstation."""

from pathlib import Path
import bpy, sys, json, hashlib
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as c

args = sys.argv[sys.argv.index("--") + 1 :]
scratch = Path(args[0])
frame = int(args[1])
scene = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = scene
scene.frame_set(frame)
dg = bpy.context.evaluated_depsgraph_get()
parts, _ = c.gather()
rows = []
meshes = {}
for p in parts:
    h = p.local
    if h + "v" not in meshes:
        inv = np.linalg.inv(p.matrix)
        meshes[h + "v"] = np.asarray(p.xyz @ inv[:3, :3].T + inv[:3, 3], np.float32)
        meshes[h + "f"] = np.asarray(p.faces, np.int32)
    rows.append((p.name, p.instance_root, p.local, p.matrix.tolist()))
roots = {
    k: np.array(o.evaluated_get(dg).matrix_world).tolist()
    for k, o in c.stations().items()
}
curves = {}
for ob in scene.objects:
    if ob.type != "CURVE" or not any(
        k in ob.name.lower()
        for k in ("branch", "aux", "motor cable", "loom", "condenser supply")
    ):
        continue
    obj = ob.evaluated_get(dg)
    mp = obj.matrix_world
    pts = []
    for spline in obj.data.splines:
        if spline.type == "BEZIER":
            pts += [
                [(mp @ b.co)[:], (mp @ b.handle_left)[:], (mp @ b.handle_right)[:]]
                for b in spline.bezier_points
            ]
    if pts:
        curves[ob.name] = dict(radius=obj.data.bevel_depth, points=pts)
scratch.mkdir(exist_ok=True)
(scratch / f"scene-{frame}.json").write_text(
    json.dumps(
        {
            "native_sha256": hashlib.sha256(
                Path(bpy.data.filepath).read_bytes()
            ).hexdigest(),
            "rows": rows,
            "stations": roots,
            "curves": curves,
        },
        separators=(",", ":"),
    )
)
if frame == 350 or "--meshes" in args:
    np.savez_compressed(scratch / f"geometry-{frame}.npz", **meshes)
print("EXTRACTED", frame, len(rows), len(meshes), list(curves), flush=True)
