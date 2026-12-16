"""Carry the qualified EXT geometry into the released reader-dock and HD44 workstation."""

import hashlib
import json
from pathlib import Path

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
HD44 = HERE.parent / "stand-umbilical/review/Stand-umbilical.blend"
READER = HERE.parent / "reader-dock/review/Reader-dock.blend"
EXT = OUT / "Loader-umbilical.blend"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


sources = {
    "Dry-workstation.blend": "8516115e488be376bc8aa5d54e44b4d8d89bb9b866f492d20586c56b55689ace",
    READER.name: digest(READER),
    HD44.name: digest(HD44),
    EXT.name: digest(EXT),
}
assert sources[HD44.name] == "1485c8d006b1448f1c8557525b2a6d4f6b1f8eef829dab4e974b2edec875ce77"
assert sources[READER.name] == "74ee6d8d0bf91ee843dd3236b83dfc39d10846b52bcc7df1e62c361919b4dbab"
fit = json.loads((OUT / "fit.json").read_text())
assert fit["passed"] and fit["native_sha256"] == sources[EXT.name]
bpy.ops.wm.open_mainfile(filepath=str(HD44))
scene = bpy.context.scene
scene.frame_set(1)
assert bpy.data.collections.get("Stand cable • service assembly")
for name in ("Reader dock • fixed receiver", "Reader dock • removable frame"):
    assert bpy.data.collections.get(name)
removed = []
superseded = {
    "Local controller • link receptacle",
    "Local controller • keyed plug",
    "Local controller • moulded boot",
    "Local port marking",
    "Field 1 EXT panel pigtail",
}
for net in ("HK12", "HRET"):
    superseded.add("AX09 | " + net + " original J1 continuation")
    if "EXT WAGO PH branch 1" in fit["tray_internal_wires"]:
        superseded.update(["AX09 | " + net + " incoming EXT", "AX09 | " + net + " to J3"])
for o in list(bpy.data.objects):
    if o.name.startswith("EXT |") or o.name in superseded:
        removed.append(o.name)
        bpy.data.objects.remove(o, do_unlink=True)
assert superseded.issubset(removed)
machined = ("04 | Fixed rear bulkhead", "Service deck")
original = [bpy.data.objects[name] for name in machined]
with bpy.data.libraries.load(str(EXT), link=False) as (source, loaded):
    loaded.collections = ["EXT field umbilical"]
    loaded.objects = list(machined)
assembly = loaded.collections[0]
scene.collection.children.link(assembly)
for target, donor in zip(original, loaded.objects):
    assert np.allclose(target.matrix_local, donor.matrix_local)
    assert [(m.type, m.name) for m in target.modifiers] == [
        (m.type, m.name) for m in donor.modifiers
    ]
    assert len(donor.data.polygons) > 100
    target.data = donor.data
    bpy.data.objects.remove(donor, do_unlink=True)
scene.name = "Docked reader with both field leads"
scene.collection["field_lead_baseline"] = sources["Dry-workstation.blend"]
scene.collection["field_merge_sources"] = json.dumps(sources)
scene.frame_set(350)
bpy.context.view_layer.update()
destination = OUT / "Cabled-workstation.blend"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(destination), compress=True)
receipt = dict(
    sources=sources,
    output_sha256=digest(destination),
    removed_objects=sorted(removed),
    replaced_fixed_mesh_data=machined,
    appended_collection=assembly.name,
)
(OUT / "merge.json").write_text(json.dumps(receipt, indent=2) + "\n")
print("Cabled workstation", receipt["output_sha256"])
