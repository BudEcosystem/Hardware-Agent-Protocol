"""Merge two independently checked assemblies onto their exact common dressed donor."""

from pathlib import Path
import hashlib
import importlib.util
import json
import sys
import bpy

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parent
STAGE = DESIGN / "stage-drive"
STAY = DESIGN / "service-stay"
DRESSED = DESIGN / "distal-reader/cable-dress/review/Dressed-distal-workstation.blend"
STAGE_NATIVE = STAGE / "review/Stage-drive-study.blend"
STAY_NATIVE = STAY / "review/Stay-workstation.blend"
OUTPUT = HERE / "review/Workstation.blend"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def build(output, motion=True):
    inputs = {
        DRESSED: "f5d0e00405acfcd0c060b7051d38ee4b2b0b18c9d02db6f566a042ef27917b9b",
        STAY_NATIVE: "f5f4d136c33a1b0b10770b60ad5ca74fe84ebf51b6128cbd98e55baeb0b6f67e",
        STAGE_NATIVE: "6fe58160469fafce549abc2f28d5bc3534e1f025c54e2d9ce40b9f3d804d2644",
        STAGE
        / "cad/Stage-drive-first-article.step": "a519d006ffa782b6b0c026b2017a635360ae7801056603425221f700d3d85edc",
    }
    assert all(sha(p) == v for p, v in inputs.items())
    bpy.ops.wm.open_mainfile(filepath=str(DRESSED))
    stay = load("integrated_stay_patch", STAY / "apply.py")
    stay.apply()
    with bpy.data.libraries.load(str(STAGE_NATIVE), link=False) as (available, target):
        name = "Stage drive first article"
        assert name in available.collections
        target.collections = [name]
    group = target.collections[0]
    assert group["source_sha256"] == inputs[DRESSED]
    old = json.loads(group["replaced"])
    assert len(old) == 22 and len(group.objects) == 76
    for item in old:
        bpy.data.objects.remove(bpy.data.objects[item], do_unlink=True)
    scene = bpy.context.scene
    scene.collection.children.link(group)
    scene["Stage integration source hashes"] = json.dumps(
        {str(p.relative_to(DESIGN)): v for p, v in inputs.items()}, sort_keys=True
    )
    if motion:
        load("integrated_stage_motion", HERE / "motion.py").install(scene, group)
    scene.frame_set(350)
    scene.camera = bpy.data.objects["Cover | operator overview"]
    scene.render.filepath = "//Workstation.png"
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 64
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 2080
    scene.render.resolution_y = 1248
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(output.resolve()), compress=True)


if __name__ == "__main__":
    if "--" in sys.argv:
        build(
            Path(sys.argv[sys.argv.index("--") + 1]), motion="--neutral" not in sys.argv
        )
    else:
        build(OUTPUT)
