"""Check straight service release of AX04 with its fork retained on the pod."""

from pathlib import Path
import sys
import json
import numpy as np
import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import verify as v  # noqa: E402

st = "Stage Y"
parts, _ = v.c.gather()
m = v.c.stationdata()[st][1]
axis = m[:3, 2]
own = [p for p in parts if p.instance_root == st]
cups = [p for p in own if p.name.startswith("small •")]
removed = (
    "Stay • M4 clamping stud",
    "Stay • flush M4 cap",
    "Stay • clamp washer",
    "Stay • compliant shoe",
    "Stay • captive rail guide",
)
moving = [p for p in own if not p.name.startswith("small •") and p.name not in removed]
# Park the disconnected field plug and its short flexible branch clear of the motion.
external = [p for p in parts if p.instance_root != st]
lead_prefixes = tuple(
    st + " • " + s
    for s in ("cable backshell", "tail relief", "plug contact", "loom branch")
)
leadnames = sorted(set(p.name for p in external if p.name.startswith(lead_prefixes)))
fixed = [p for p in external if p.name not in leadnames]
for p in cups:
    off = (
        13.2 * m[:3, 0]
        if p.motion == "keeper"
        else (-0.35 * axis if p.motion == "detent" else np.zeros(3))
    )
    fixed.append(v.q.mesh(p.name, p.xyz + off, p.faces))
    fixed[-1].instance_root = st
lower = np.array([p.low for p in fixed])
upper = np.array([p.high for p in fixed])
hits = {}
for p in moving:
    dv = 12 * axis
    low = np.minimum(p.low, p.low + dv)
    high = np.maximum(p.high, p.high + dv)
    ids = np.flatnonzero(np.all(upper >= low, axis=1) & np.all(lower <= high, axis=1))
    if not len(ids):
        continue
    env = v.q.prism(p, dv)
    bad = v.q.hits(env, [fixed[i] for i in ids])
    if bad:
        hits[p.name] = bad
assert len(moving) == 284 and len(cups) == 12 and not hits, hits
out = {
    "sha256": v.sha(Path(bpy.data.filepath)),
    "station": st,
    "stroke_mm": 12,
    "fixed_cup_keeper_shift_mm": 13.2,
    "spring_ball_depression_mm": 0.35,
    "removed_M4_and_loose_foot_parts": removed,
    "field_plug_and_branch_to_park": leadnames,
    "moving_mesh_instances": len(moving),
    "retained_coupling_members": len(cups),
    "reported_contacts": hits,
}
(HERE / "review/stage-y-removal.json").write_text(json.dumps(out, indent=2) + "\n")
