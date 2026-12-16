"""Require identical original drawable inventories and transforms at five inherited action frames."""

from pathlib import Path
from collections import Counter
import hashlib
import json
import sys
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import build  # noqa: E402

sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as w  # noqa: E402


def snapshot(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    out = {}
    for frame in (350, 431, 495, 803, 1211):
        bpy.context.scene.frame_set(frame)
        parts, _ = w.gather()
        rows = Counter(
            (p.instance_root, p.name, p.local, p.matrix.astype("<f4").tobytes())
            for p in parts
            if not p.name.startswith(build.PRE)
        )
        out[frame] = rows
    return out


a = snapshot(build.OLD)
b = snapshot(build.OUT)
for f in a:
    change = list((a[f] - b[f]).elements()) + list((b[f] - a[f]).elements())
    print("diff", f, [(x[0], x[1]) for x in change], flush=True)
    assert not change, (f, [(x[0], x[1]) for x in change])
(P / "review/donor.json").write_text(
    json.dumps(
        dict(
            donor_sha256=hashlib.sha256(build.OLD.read_bytes()).hexdigest(),
            native_sha256=hashlib.sha256(build.OUT.read_bytes()).hexdigest(),
            identical_original_instances_by_frame={
                k: sum(v.values()) for k, v in a.items()
            },
            comparison="Exact evaluated triangulations and float32 local-to-world matrices for every visible original mesh/curve/font instance.",
        ),
        indent=2,
    )
    + "\n"
)
