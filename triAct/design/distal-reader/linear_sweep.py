"""Continuous selector interaction for new solids relative to the independently moving shaft and plunger."""

import json
import sys
import hashlib
import copy
from pathlib import Path
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import build  # noqa: E402
import service  # noqa: E402

sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as w  # noqa: E402


def main():
    iris, beam = build.mechanisms()
    iris.height(0)
    iris.pose(0)

    def shot(pos):
        beam.pose(pos)
        parts, _ = w.gather()
        # The local spatial search margin exceeds every registered selector/plunger excursion.
        region = [
            p
            for p in parts
            if np.all(p.low < (100, 10, 311))
            and np.all(p.high > (18, -112, 200))
            and " | Tag " not in p.name
        ]
        groups = {}
        for p in region:
            groups.setdefault((p.name, p.instance_root), []).append(p)
        return {(key, i): p for key, vals in groups.items() for i, p in enumerate(vals)}

    a = shot(-1)
    b = shot(1)
    new = [k for k, x in a.items() if x.name.startswith(build.PRE + "beam | ")]
    pure = {}
    non = []
    for k, x in a.items():
        if k not in b:
            continue
        y = b[k]
        dv = y.xyz - x.xyz
        if np.max(np.abs(dv - dv[0])) < 0.00008:
            pure[k] = dv[0]
        else:
            non.append(k)

    def bounds(k):
        return (
            np.minimum(a[k].low, b[k].low),
            np.maximum(a[k].high, b[k].high),
        )

    rows = []
    unproved = []
    hits = []
    wire_checked = []
    for k in new:
        x = a[k]
        xlo, xhi = bounds(k)
        for j, y in a.items():
            if j == k or j not in b:
                continue
            ylo, yhi = bounds(j)
            if np.any(xlo > yhi + 0.00008) or np.any(xhi < ylo - 0.00008):
                continue
            if j not in pure:
                if (
                    y.name == "AX08 | Continuous NiTi core"
                    and np.linalg.norm(pure[k]) < 0.00008
                ):
                    # Only the end rings change, each coaxially over its fixed round
                    # guide. The union of both longest free spans contains every pose.
                    yy = b[j]
                    assert np.allclose(
                        y.xyz[32:-32], yy.xyz[32:-32], atol=0.00006, rtol=0
                    )
                    env = copy.copy(y)
                    env.xyz = y.xyz.copy()
                    env.tree = None
                    for end, adj in (
                        (slice(0, 32), slice(32, 64)),
                        (slice(-32, None), slice(-64, -32)),
                    ):
                        options = (y.xyz[end], yy.xyz[end])
                        centre = y.xyz[adj].mean(0)
                        env.xyz[end] = max(
                            options,
                            key=lambda ring: np.linalg.norm(ring.mean(0) - centre),
                        )
                    env.low = env.xyz.min(0)
                    env.high = env.xyz.max(0)
                    if w.solid_hit(x, env):
                        hits.append([x.name, y.name])
                    wire_checked.append([x.name, y.name])
                    continue
                unproved.append([x.name, y.name])
                continue
            dv = pure[k] - pure[j]
            if np.max(np.abs(dv)) < 0.00008:
                continue
            # Move the simpler trimesh in the relative frame. Both OEM slide and cam
            # follower use exactly the same nonnegative scalar travel throughout.
            if len(x.faces) < len(y.faces):
                probe = service.swept_surface(x, dv)
                other = y
            else:
                probe = service.swept_surface(y, -dv)
                other = x
            if w.solid_hit(probe, other):
                hits.append([x.name, y.name])
            rows.append([x.name, y.name, round(float(np.linalg.norm(dv)), 4)])
    print("LINEAR", rows, "hits", hits, "unproved", unproved)
    # Fixed formed core is partly shape-keyed. Its exposed moving upper ring and bent
    # bulk conduit are conservatively separated from the new geometry by local bounds
    # below; any additional non-linear candidate must be investigated.
    assert not hits and not unproved, (hits, unproved)
    grip = a[next(k for k in a if k[0][0] == "AX08 | B10 Lower selector jaw")]
    flag = a[next(k for k in new if "spring and formed flag" in k[0][0])]
    vals = dict(
        chamber_end_to_flag_face_mm=float(flag.low[0] - 30),
        flag_lip_to_capturing_jaw_mm=float(grip.low[0] - 31.3),
    )
    (P / "review/selector-sweep.json").write_text(
        json.dumps(
            dict(
                native_sha256=hashlib.sha256(build.OUT.read_bytes()).hexdigest(),
                stroke_mm=beam.g.selector_travel_mm(18),
                closest_retracted_mount_datums=vals,
                moving_pairs=rows,
                variable_free_end_envelopes=wire_checked,
                stationary_relative_pairs_checked_in="fit.json",
                unresolved=unproved,
                intersections=hits,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
