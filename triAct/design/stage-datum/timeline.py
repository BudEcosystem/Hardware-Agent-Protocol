"""Additional sampled optical states in the unmodified assembled operating timeline."""

import json, sys
from pathlib import Path
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import check as c

s = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = s
rows = []
for frame in (350, 431, 495, 803, 1211, 1500, 1532, 1596):
    s.frame_set(frame)
    obs = c.objects()
    parked = [o for o in obs if o.g != "moving"]
    hits = {}
    for i, (x, y) in (c.FIXED | c.MOVING).items():
        dx, dy = (12.85, 10.85) if i in c.MOVING else (3.85, 3.85)
        hits[i] = c.pyramid(parked, x - dx, x + dx, y - dy, y + dy)
    rows.append(dict(frame=frame, intersections=hits))
    if frame == 350:
        own = [o for o in obs if o.g]
        contacts = sorted(
            {tuple(sorted((a, b))) for a, b in c.static(own, own) if a != b}
        )
target = (
    Path(sys.argv[sys.argv.index("--output") + 1])
    if "--output" in sys.argv
    else P / "review/timeline.json"
)
target.write_text(
    json.dumps(
        dict(
            native_sha256=c.sha(bpy.data.filepath),
            frames=rows,
            toolkit_contacts=contacts,
        ),
        indent=2,
    )
    + "\n"
)
