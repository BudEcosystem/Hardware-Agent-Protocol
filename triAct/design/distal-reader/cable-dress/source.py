"""Reopen both files and compare every inherited mesh fingerprint outside the two replaced tails."""

import sys
import hashlib
import json
from pathlib import Path
from collections import Counter
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import assemble as A  # noqa: E402
import audit  # noqa: E402

IGNORE = {"DR | iris | USB proximal cable", "DR | beam | USB proximal cable"}


def read(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    res = {}
    for frame in (350, 431, 495, 803, 1211):
        bpy.context.scene.frame_set(frame)
        parts, _ = audit.native.gather()
        res[frame] = Counter(
            (p.instance_root, p.name, p.local, p.matrix.astype("f4").tobytes())
            for p in parts
            if p.name not in IGNORE and not p.name.startswith(A.PRE)
        )
    return res


a = read(A.DONOR)
b = read(A.OUT)
assert a == b
(P / "review/donor.json").write_text(
    json.dumps(
        dict(
            source_sha256=A.SHA,
            native_sha256=hashlib.sha256(A.OUT.read_bytes()).hexdigest(),
            replaced=sorted(IGNORE),
            unchanged_original_mesh_instances={
                k: sum(val.values()) for k, val in a.items()
            },
        ),
        indent=2,
    )
    + "\n"
)
