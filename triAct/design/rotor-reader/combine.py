"""Append only the frozen, independently registered XY reference to the rotor workstation."""

from pathlib import Path
import hashlib, sys, importlib.util
import bpy
from mathutils import Vector

P = Path(__file__).resolve().parent


def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def run():
    reader = Path(bpy.data.filepath)
    st = P.parent / "stage-datum/review/Stage-datum-workstation.blend"
    assert (
        digest(st) == "01a17103e8145a22a9aa5ea937cc2cc6711381b01cacf0aa9fc82484510acefe"
    )
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    s.frame_set(350)
    key = "Absolute stage witness"
    assert bpy.data.collections.get(key) is None
    with bpy.data.libraries.load(str(st), link=False) as (src, dst):
        assert key in src.collections
        dst.collections = [key]
    s.collection.children.link(dst.collections[0])
    revise = P.parent / "stage-datum/foot21/apply.py"
    spec = importlib.util.spec_from_file_location("positive_marker_21", revise)
    update = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(update)
    update.apply()
    s["fixed21_correction_sha256"] = digest(revise)
    s["rotor_native_sha256"] = digest(reader)
    s["stage_datum_native_sha256"] = digest(st)
    tgt = Vector((-10, 40, 107))
    cam = bpy.data.cameras.new("Complete installation | operator")
    o = bpy.data.objects.new("Complete installation | operator", cam)
    s.collection.objects.link(o)
    o.location = tgt + Vector((445, -990, 1040))
    o.rotation_euler = (tgt - o.location).to_track_quat("-Z", "Y").to_euler()
    cam.type = "ORTHO"
    cam.ortho_scale = 1110
    cam.clip_start = 0.1
    cam.clip_end = 5500
    s.camera = o
    cam2 = bpy.data.cameras.new("Complete installation | rear harness")
    o2 = bpy.data.objects.new(cam2.name, cam2)
    s.collection.objects.link(o2)
    target = Vector((85, 72, 95))
    o2.location = target + Vector((530, 800, 595))
    o2.rotation_euler = (target - o2.location).to_track_quat("-Z", "Y").to_euler()
    cam2.type = "ORTHO"
    cam2.ortho_scale = 780
    cam2.clip_end = 5500
    s.render.resolution_x = 2000
    s.render.resolution_y = 1320
    s.render.resolution_percentage = 100
    s.cycles.samples = 40
    bpy.context.preferences.filepaths.save_version = 0
    dest = P / "review/Complete-workstation.blend"
    if "--" in sys.argv:
        dest = Path(sys.argv[sys.argv.index("--") + 1])
    bpy.ops.wm.save_as_mainfile(filepath=str(dest), compress=True)


if __name__ == "__main__":
    run()
