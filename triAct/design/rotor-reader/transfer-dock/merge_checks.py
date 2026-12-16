"""Collect completed independent native runs on consecutive motion windows."""

import json
from pathlib import Path
from hashlib import sha256

P = Path(__file__).resolve().parent
data = [json.loads((Path("/tmp") / f"triact-dock-part-{i}.json").read_text()) for i in range(4)]
dig = sha256((P / "review/Transfer-dock.blend").read_bytes()).hexdigest()
assert {r["native_sha256"] for r in data} == {dig}
result = dict(native_sha256=dig, frames=sorted(set(fr for d in data for fr in d["frames"])))
assert set(range(1, 313)) <= set(result["frames"]) and 1950 in result["frames"]
for k in ["host_contacts", "glass_against_original", "dock_internal_contacts"]:
    dd = {}
    for d in data:
        for name, ranges in d[k].items():
            for lo, hi in ranges:
                dd.setdefault(name, set()).update(range(lo, hi + 1))
    result[k] = {}
    for name, vals in dd.items():
        intervals = []
        for f in sorted(vals):
            if intervals and intervals[-1][1] + 1 == f:
                intervals[-1][1] = f
            else:
                intervals.append([f, f])
        result[k][name] = intervals
for k in ["registered_seat_case_mm", "full_18x14_mm_retracted_receiver_sweep_contact"]:
    result[k] = {n: v for d in data for n, v in d[k].items()}
assert not result["full_18x14_mm_retracted_receiver_sweep_contact"]
assert not [
    p
    for p in result["host_contacts"]
    if "Glass slide" in p and all(sub not in p for sub in ("silicone edge", "urethane end pad"))
]
assert not [
    p
    for p in result["dock_internal_contacts"]
    if "ground antirotation follower" in p and "insulated probe socket" in p
]
(P / "review/fit.json").write_text(json.dumps(result, indent=2) + "\n")
