"""Compose the released brake and fixed slide reader in the common millimetre frame."""

from pathlib import Path
import hashlib
import json
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
DES = HERE.parent
BRAKE = DES / "index-brake/review/Index-brake.blend"
READER = DES.parent / "loader/identity/review/Slide-identity.blend"
FIT = READER.parent / "station-fit.json"
BASE = DES / "hub-chassis/review/Installed-workstation.blend"
TILE_DIR = DES.parent / "electronics/axis-power-loader"
TILE = TILE_DIR / "review/AX09-loader-fit.blend"
OUT = HERE / "review"
SOURCES = {
    TILE: "2d64396b5e2178e81da76a19d54c847bd8b313478f0b17b634fd5f64a14a9211",
    BASE: "ca3af682fbd7161a75d073ead2f9902f2f66097dc07c1dea74d5fb78adc88af9",
    BRAKE: "7c2997f20e29fae54552a5d85c6287a5ae2aa298e3561571a48ca20da2d9f778",
    READER: "353c98be1a704e19aa0bd5077f92468319c35bc7a84f39f56baf05c12e22fd58",
}
NAME = "Dry workstation"
STATION = "Fixed slide identity station"
LIFT = "Magazine Z indexing carriage"
SLIDE = "Specimen slide on stage"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_tray(scene):
    """Import the complete independently audited tray, preserving its bench datums."""
    proof = json.loads((TILE_DIR / "review/tray-fit.json").read_text())
    board_hash = sha(TILE_DIR / "axis-power-loader.kicad_pcb")
    assert proof["native_sha256"] == sha(TILE) and proof["board_sha256"] == board_hash
    assert proof["source_tray_sha256"] == sha(
        DES / "loader-tray/review/Loader-tray.blend"
    )
    assert (
        not proof["unexpected_contacts"]
        and not proof["plug_6mm_axial_withdrawal_obstructions"]
    )
    name = "Loader tray • bench assembly"
    old = bpy.data.collections[name]
    assert len(bpy.data.scenes) == 1 and old in scene.collection.children[:]
    old_parts = list(old.all_objects)
    subcollections = list(old.children_recursive)
    for ob in old_parts:
        assert len(set(ob.users_collection) - set(subcollections + [old])) == 0, ob.name
        bpy.data.objects.remove(ob, do_unlink=True)
    for collection in reversed(subcollections):
        bpy.data.collections.remove(collection)
    bpy.data.collections.remove(old)
    with bpy.data.libraries.load(str(TILE), link=False) as (available, imported):
        assert name in available.collections
        imported.collections = [name]
    scene.collection.children.link(imported.collections[0])
    assert (
        bpy.data.collections["AX09 • separately supplied pod"]
        in imported.collections[0].children[:]
    )
    return {
        TILE.name: proof["native_sha256"],
        "axis-power-loader.kicad_pcb": board_hash,
    }


def assemble():
    for path, expected in SOURCES.items():
        if sha(path) != expected:
            raise ValueError(f"Released native source changed: {path}")
    fit = json.loads(FIT.read_text())
    assert fit["baseline_sha256"] == SOURCES[BASE]
    brake_fit = json.loads((BRAKE.parent / "fit.json").read_text())
    assert brake_fit["parent_sha256"] == SOURCES[BASE]
    assert brake_fit["native_sha256"] == SOURCES[BRAKE]
    bpy.ops.wm.open_mainfile(filepath=str(BRAKE))
    scene = bpy.context.scene
    scene.name = NAME
    sources = {p.name: h for p, h in SOURCES.items()}
    sources.update(replace_tray(scene))
    scene.collection["dry_workstation_source_hashes"] = json.dumps(
        sources, sort_keys=True
    )
    station = bpy.data.collections.new(STATION)
    scene.collection.children.link(station)
    lift, slide = bpy.data.objects[LIFT], bpy.data.objects[SLIDE]
    hardware = set(fit["hardware_bounds_mm"])
    with bpy.data.libraries.load(str(READER), link=False) as (available, insert):
        labels = {
            n
            for n in available.objects
            if n.startswith(("Stage label quiet zone", "Shelved "))
            or n == "Stage UID mark"
        }
        names = sorted(hardware | labels | {"Camera | Slide label"})
        assert (
            len(hardware) == 25
            and len(labels) == 12
            and all(n in available.objects for n in names)
        )
        insert.objects = list(names)
    for name, obj in zip(names, insert.objects):
        assert name == obj.name, (name, obj.name)
        if name in labels:
            obj.parent = (
                slide if name in {"Stage UID mark", "Stage label quiet zone"} else lift
            )
        station.objects.link(obj)
    for obj in bpy.data.objects:
        if obj.name == "Slide identifier" or obj.name.startswith("Label • scan bars"):
            obj.hide_render = True
    # Frame 312 ends the released handoff, with the complete slide seated and jaws
    # open. Extend the same X axis to the identity station’s confirmed clear pose.
    scene.frame_set(312)
    carriage = bpy.data.objects["Slide transfer X"]
    assert abs(carriage.location.x + 12) < 0.001
    for curve in carriage.animation_data.action.fcurves:
        curve.keyframe_points[-1].interpolation = "LINEAR"
        x = -174 if curve.array_index == 0 else curve.evaluate(312)
        key = curve.keyframe_points.insert(350, x)
        key.interpolation = "LINEAR"
        curve.update()
    scene.frame_end = 350
    scene.frame_set(350)
    for name, frame in [
        ("Stage unload", 1),
        ("Slot 04 parked", 164),
        ("Glass seated; jaws released", 298),
        ("Fixed camera acquisition", 350),
    ]:
        scene.timeline_markers.new(name, frame=frame)
    camera = scene.camera.copy()
    camera.data = scene.camera.data.copy()
    camera.name = "Dry workstation overview"
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 880
    camera.data.clip_end = 4000
    scene.collection.objects.link(camera)
    camera.location = (370, -1100, 585)
    camera.rotation_euler = (
        (Vector((22, -25, 168)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    scene.camera = camera
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.region_3d.view_perspective = "CAMERA"
    scene.render.filepath = "//"
    bpy.context.preferences.filepaths.save_version = 0
    OUT.mkdir(exist_ok=True)
    bpy.ops.wm.save_as_mainfile(
        filepath=str(OUT / "Dry-workstation.blend"), compress=True
    )
    print("Assembled dry workstation", len(station.objects), flush=True)


if __name__ == "__main__":
    assemble()
