"""Check physical insulation bodies against all reader clips, sleeve and connector solids."""

from pathlib import Path
import sys
import json
import hashlib
import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import assemble as A  # noqa: E402
import audit  # noqa: E402
from route import network  # noqa: E402

ps, _ = audit.native.gather()
mine = [o for o in ps if o.name.startswith(A.PRE)]
rows = []
for i, x in enumerate(mine):
    if bpy.data.objects[x.name]["harness_role"] != "conductor":
        continue
    for y in mine:
        if x.name == y.name or np.any(x.low > y.high) or np.any(y.low > x.high):
            continue
        if audit.native.solid_hit(x, y):
            rows.append([x.name, y.name])
print("INTERNAL", rows, flush=True)
r, info = network()
record = {}
for st, data in info.items():
    p = data["branch"]
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    i = (
        int(np.argmin(np.linalg.norm(p - [-56, -37, 41], axis=1)))
        if st == "iris"
        else np.searchsorted(s, 128)
    )
    record[st] = dict(
        developed_mm=float(s[i]),
        chord_mm=float(np.linalg.norm(p[i] - p[0])),
        distributable_excess_mm=float(s[i] - np.linalg.norm(p[i] - p[0])),
    )
(P / "review/insulation.json").write_text(
    json.dumps(
        dict(
            native_sha256=hashlib.sha256(A.OUT.read_bytes()).hexdigest(),
            first_anchored_span=record,
            actual_mesh_contacts=rows,
        ),
        indent=2,
    )
    + "\n"
)

expected = set()
for st in ("iris", "beam"):
    k = "Reader loom | " + st + " "
    expected.add((k + "USB", k + "USB-A relief"))
    for pol, term in [
        ("positive", "series resistor first lead"),
        ("return", "separate 0V splice"),
    ]:
        expected.add((k + pol, k + "LED " + pol + " terminal"))
        expected.add((k + pol, k + term))
assert set(map(tuple, rows)) == expected, set(map(tuple, rows)) ^ expected
