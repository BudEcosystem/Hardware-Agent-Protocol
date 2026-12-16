"""Compare every visible original mesh, in world coordinates, with the field-cable donor."""

import bpy, sys, json, hashlib
from pathlib import Path
from importlib.util import spec_from_file_location, module_from_spec
from collections import defaultdict
import numpy as np

P = Path(__file__).resolve().parent
D = P.parent
source = Path(sys.argv[sys.argv.index("--") + 1])
out = (
    Path(sys.argv[sys.argv.index("--") + 2])
    if len(sys.argv) > sys.argv.index("--") + 2
    else P / "review"
)
spec = spec_from_file_location("field_shapes", D / "dry-workstation/verify.py")
dry = module_from_spec(spec)
spec.loader.exec_module(dry)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()


def inventory():
    bpy.context.scene.frame_set(350)
    grouped = defaultdict(list)
    for p in dry.gathered():
        evidence = hashlib.sha256()
        evidence.update(np.round(p["v"], 4).astype("<f4").tobytes())
        evidence.update(p["f"].astype("<i4").tobytes())
        grouped[p["name"]].append(evidence.hexdigest())
    return {k: sorted(v) for k, v in grouped.items()}


native = Path(bpy.data.filepath)
combined = inventory()
fn = bpy.data.collections["Objective reader • independent barrel and detent"]
kit = {o.name for o in fn.all_objects if o.type in ("CURVE", "MESH", "FONT")}
camera = np.asarray(bpy.data.objects["Camera | Slide label"].matrix_world).copy()
assert sha(source) == bpy.context.scene.collection["Combined cabled source"]
bpy.ops.wm.open_mainfile(filepath=str(source.resolve()))
base = inventory()
assert np.allclose(
    camera, np.asarray(bpy.data.objects["Camera | Slide label"].matrix_world)
)
missing = set(base) - set(combined)
added = set(combined) - set(base)
changed = sorted(k for k in (set(base) & set(combined)) if base[k] != combined[k])
assert not missing and added == kit and changed == ["Turret • pulley hanger"], (
    missing,
    added ^ kit,
    changed,
)
report = {
    "cabled_donor_sha256": sha(source),
    "model_sha256": sha(native),
    "existing_visible_mesh_instances": sum(map(len, base.values())),
    "retained_unique_names": len(base),
    "added_visible_objects": len(added),
    "only_revised_existing_mesh": changed[0],
    "mesh_comparison": "same per-face indices and world coordinates rounded to 0.0001mm at seated frame 350",
    "camera_transform_unchanged": True,
}
(out / "provenance.json").write_text(json.dumps(report, indent=2) + "\n")
print(report)
