"""Read both real assemblies and bound their simultaneously swept service volumes."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from verify import MODEL, OUT, dry, locate
from layout import WIRE_OD, N, route

sibling = HERE.parent / "stand-umbilical"
native = sibling / "review/Stand-umbilical.blend"
spec = importlib.util.spec_from_file_location("stand_service", sibling / "layout.py")
stand = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stand)
assert Path(bpy.data.filepath) == MODEL
with bpy.data.libraries.load(str(native), link=False) as (source, loaded):
    loaded.collections = ["Stand cable • service assembly"]
added = loaded.collections[0]
bpy.context.scene.collection.children.link(added)
bpy.context.scene.frame_set(1)
allparts = dry.gathered()
other = [q for q in allparts if q["name"].startswith("Stand lead | ")]
ours = [q for q in allparts if locate(q)]
assert len(ours) >= 137 and len(other) >= 20
# Convex hull bound for the ENTIRE family of moving cubic stand-cable curves.
# Both Bezier tangent lengths are bounded in the sibling's solver and the far
# endpoint translates along +Y by up to STROKE. Inflate for maximum jacket OD.
control = [stand.START, *(stand.controls(pull)[1] for pull in (0, stand.STROKE/2, stand.STROKE))]
for pull in (0, stand.STROKE):
    end = stand.END + [0, pull, 0]
    control.extend([end, end - 30 * stand.FINAL_AXIS, end - 105 * stand.FINAL_AXIS])
control = np.asarray(control)
cable_box = np.array([control.min(0) - stand.OD / 2, control.max(0) + stand.OD / 2])
stand_boxes = []
for q in other:
    box = np.array([q["lo"], q["hi"]])
    if "exposed jacket" in q["name"]:
        box = cable_box
    else:
        # Conservative inclusion of fixed boot, board and fixed jackposts in the
        # same allowed +Y stroke as the hood and socket cannot increase clearance.
        box[1, 1] += stand.STROKE
    stand_boxes.append((box, q["name"]))
gap = (1e6, "", "")
jacket_gap = (1e6, "")
ref = json.loads((OUT / "fit.json").read_text())
assert ref["passed"] and ref["native_sha256"] == hashlib.sha256(MODEL.read_bytes()).hexdigest()
shift = ref["continuous_service_envelopes"]["jacket_displacement_upper_bound_mm"]
line = route(step=0.65)
maxstep = np.linalg.norm(np.diff(line, axis=0), axis=1).max()
for box, name in stand_boxes:
    for q in ours:
        group = locate(q)
        if group == "Field cable":
            continue
        bounds = np.array([q["lo"], q["hi"]])
        if group in ("Hub male plug", "Tray female plug"):
            direction = N[q["original"]["end"]] * 16
            bounds[0] += np.minimum(direction, 0)
            bounds[1] += np.maximum(direction, 0)
        gap = min(gap, (dry.gap(bounds, box), q["name"], name))
    d = np.linalg.norm(np.maximum(np.maximum(box[0] - line, line - box[1]), 0), axis=1)
    jacket_gap = min(jacket_gap, (float(min(d) - WIRE_OD / 2 - maxstep / 2 - shift), name))
assert min(gap[0], jacket_gap[0]) > 0
out = dict(
    EXT_native_sha256=ref["native_sha256"],
    HD44_native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
    HD44_layout_sha256=hashlib.sha256((sibling / "layout.py").read_bytes()).hexdigest(),
    HD44_actual_new_objects=len(other),
    HD44_jacket_swept_bounding_box_mm=cable_box.tolist(),
    continuous_rigid_EXT_to_HD44_clearance_lower_bound_mm=gap,
    continuous_EXT_jacket_to_HD44_clearance_lower_bound_mm=jacket_gap,
    domain="Both EXT ends independently move 0–16 mm, HD44 end 0–22 mm. Bounds include all intermediate positions and inflated cable radii.",
)
(OUT / "neighbor.json").write_text(json.dumps(out, indent=2) + "\n")
print("Adjacent lead clearance", gap, jacket_gap)
