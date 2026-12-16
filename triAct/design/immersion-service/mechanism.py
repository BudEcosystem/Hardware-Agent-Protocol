"""Relative continuous motion of independently moving service members, using saved mesh facets."""

import sys
import json
import hashlib
import math
from pathlib import Path
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from verify import read, F, CHANNEL, TRAVEL  # noqa: E402

sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from index_check import check_sweep  # noqa: E402


def pose(tool, x=0, y=0, z=0):
    grps = ("fixed", "selector", "bank", "glass", "oil", "lens")
    return {
        g: np.array(
            (
                x if g != "fixed" else 0,
                y if g == tool else 0,
                z if g not in ("fixed", "selector") else 0,
            ),
            dtype=float,
        )
        for g in grps
    }


def swept(p, q, p0, p1, q0, q1):
    d = (p1 - p0) - (q1 - q0)
    distance = np.linalg.norm(d)
    if distance < 1e-6:
        return
    start = p0 - q0
    if np.any(p["lo"] + np.minimum(start, start + d) >= q["hi"] - 1e-5) or np.any(
        q["lo"] >= p["hi"] + np.maximum(start, start + d) - 1e-5
    ):
        return
    rot = np.array(Vector(d).rotation_difference(Vector((0, 0, 1))).to_matrix())

    def relative(m, loc):
        v = (m["v"] + loc) @ rot.T
        return dict(v=v, f=m["f"], lo=v.min(0), hi=v.max(0), tree=None)

    return check_sweep(relative(p, start), relative(q, 0), 0.0, distance)


def main():
    parts = [p for p in read() if p["g"] in ("fixed", "selector", "bank", "glass", "oil", "lens")]
    hits = set()
    tested = 0
    phases = []

    def motion(name, prior, nxt):
        nonlocal tested
        phases.append(name)
        for i, p in enumerate(parts):
            for q in parts[i + 1 :]:
                g, h = p["g"], q["g"]
                if g == h or np.array_equal(nxt[g] - prior[g], nxt[h] - prior[h]):
                    continue
                tested += 1
                if swept(p, q, prior[g], nxt[g], prior[h], nxt[h]):
                    hits.add((name.split(" / ")[0], p["name"], q["name"]))

    for tool, dx in (("glass", -15.5), ("lens", 15.5)):
        motion("condition " + tool, pose(tool), pose(tool, dx))
    for tool, pos in CHANNEL.items():
        x = -pos
        z = {"oil": -0.6, "glass": -2.0, "lens": 1.04}[tool]
        radius = {"oil": 0.0, "glass": 3.5, "lens": 1.6}[tool]
        idle = pose(tool)
        select = pose(tool, x)
        insert = pose(tool, x, TRAVEL)
        approach = pose(tool, x, TRAVEL, z)
        motion("select " + tool, idle, select)
        motion("insert " + tool, select, insert)
        motion("approach " + tool, insert, approach)
        # Wipe center outwards on a one-turn Archimedean spiral sampled by commanded linear segments.
        last = approach
        for j in range(1, 17) if radius else ():
            a = math.tau * j / 16
            rr = radius * j / 16
            other = pose(tool, x + rr * math.cos(a), TRAVEL + rr * math.sin(a), z)
            motion(tool + " spiral / " + str(j), last, other)
            last = other
        if radius:
            lifted = {g: v.copy() for g, v in last.items()}
            for g in ("glass", "oil", "lens", "bank"):
                lifted[g][2] = 0
            motion("release " + tool, last, lifted)
            motion("recenter " + tool, lifted, insert)
    result = dict(
        schema="triact.immersion-mechanism/1",
        sha256=hashlib.sha256(F.read_bytes()).hexdigest(),
        phases=phases,
        relative_member_paths=tested,
        collisions=sorted(hits),
        scope="Full relative linear segments for select, insertion and 16-segment center-out wipes, release and recenter. A reverse traversal of a segment has the same sweep.",
    )
    (HERE / "review/mechanism.json").write_text(json.dumps(result, indent=2) + "\n")
    print("internal", len(hits), sorted(hits)[:24])
    if hits:
        raise RuntimeError("Service mechanism interference")


if __name__ == "__main__":
    main()
