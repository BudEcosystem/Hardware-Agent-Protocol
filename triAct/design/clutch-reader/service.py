"""Geometry of reversible workshop adjustment and assembly; no unpowered return spring is assumed."""

from pathlib import Path
import sys
import json
import numpy as np
import fcl

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from fit import Part, gap
import geometry as g


def report(scratch):
    d = np.load(scratch / "core.npz")
    items = [
        Part(str(n), d["v" + str(i)], d["f" + str(i)]) for i, n in enumerate(d["names"])
    ]
    fork = next(p for p in items if p.n == g.FORK_NAME)
    exclude = {
        g.FORK_NAME,
        "Stationary stay | two-hole jacket",
        "Release • recessed escutcheon",
        "Cartridge | Removable thumb cap",
        "Cartridge | M1.2 retaining screw",
        "Release • A",
        "Release • M",
    }
    shell = set(exclude)
    head = [
        p
        for p in items
        if p.n == "CR | Rigid sensor card"
        or p.n.endswith("GP1S396HCPSF")
        or (p.n.startswith("CR | Pad ") and p.n.endswith("head"))
        or p.n.startswith("CR | head U")
    ]
    leads = [p.n for p in items if p.n.startswith("CR | Wire ")]

    def swept(moving, blockers, origin, delta, N, allowed=()):
        bad = {}
        closest = (999.0, "", "", 0.0)
        for phase in np.linspace(0, 1, N):
            shift = np.array(origin) + phase * np.array(delta)
            for a in moving:
                a.obj.setTranslation(shift)
                for b in blockers:
                    if a is b or (a.n, b.n) in allowed:
                        continue
                    if np.any(b.lo > a.hi + shift + 1.0) or np.any(
                        b.hi < a.lo + shift - 1.0
                    ):
                        continue
                    dist = max(0.0, gap(a, b))
                    if dist < 0.00001:
                        bad.setdefault(a.n + " / " + b.n, []).append(
                            round(float(phase), 3)
                        )
                    if dist < closest[0]:
                        closest = (dist, a.n, b.n, float(phase))
        return {
            "closest": closest,
            "contacts": bad,
            "continuous_lower_mm": closest[0] - 0.5 * np.linalg.norm(delta) / (N - 1),
        }

    stationary = [p for p in items if p.n not in shell]
    straight = swept([fork], stationary, [0, 0, 0], [9, 0, 0], 181)
    first = swept([fork], stationary, [0, 0, 0], [3, 0, 0], 61)
    fixed = [
        p
        for p in stationary
        if p not in head and p.n not in leads and not p.n.startswith("CR | Head screw")
    ]
    # Include relocated fork as a true fixed obstacle while the sensor card is removed.
    fixed_fork = Part("fork parked +3", fork.v + [3, 0, 0], fork.f)
    fixed.append(fixed_fork)
    mating = {
        (p.n, "CR | Tapping bracket") for p in head if p.n == "CR | Rigid sensor card"
    }
    # Lift its B-side off the boss plane before drawing it outward over the stage.
    second = swept(head, fixed, [0, 0, 0], [0.60, 0, 0], 25, allowed=mating)
    third = swept(head, fixed, [0.60, 0, 0], [0, 18.00, 0], 361)
    after = [p for p in fixed if p is not fixed_fork]
    last = swept([fork], after, [3, 0, 0], [6, 0, 0], 121)
    proof = {
        "straight_unmodified_pull_negative_control": {
            k: [min(v), max(v)] for k, v in straight["contacts"].items()
        },
        "fork_plus_X_3mm": first,
        "head_plus_X_0.60mm": second,
        "head_plus_Y_18mm": third,
        "fork_additional_plus_X_6mm": last,
    }
    fork.obj.setTranslation(np.zeros(3))
    tool = {}
    for i, (y, z) in enumerate(g.HEAD_HOLES, 1):
        # 20 mm screwdriver shaft and a 3.2 mm slot-head withdrawal with the pod
        # on the bench. A new head or fastener cannot depend on a hidden port.
        def check_cyl(x0, x1, r):
            a = fcl.CollisionObject(
                fcl.Cylinder(r, x1 - x0),
                fcl.Transform(
                    np.array([[0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]]),
                    np.array([(x0 + x1) / 2, y, z]),
                ),
            )
            out = []
            for b in items:
                if b.n in exclude or b.n == f"CR | Head screw {i}":
                    continue
                if (
                    b.lo[0] > x1
                    or b.hi[0] < x0
                    or b.lo[1] > y + r
                    or b.hi[1] < y - r
                    or b.lo[2] > z + r
                    or b.hi[2] < z - r
                ):
                    continue
                res = fcl.CollisionResult()
                if fcl.collide(a, b.obj, fcl.CollisionRequest(), res):
                    out.append(b.n)
            return out

        tool[i] = {
            "shaft_diameter_mm": 1.60,
            "straight_reach_mm": 20,
            "shaft_hits": check_cyl(15.01, 35.01, 0.80),
            "removed_head_stroke_mm": 3.2,
            "head_sweep_hits": check_cyl(14.02, 18.21, 1.51),
        }
    out = {
        "native_sha256": json.loads((P / "review/installed.json").read_text())[
            "native_sha256"
        ],
        "proper_sequence": proof,
        "open_bench_head_screws": tool,
        "removed_before_sweep": sorted(exclude - {g.FORK_NAME}),
        "scope": "Remove the shell, thumb cap and retaining screw on the bench. Support and disconnect five head leads and park them; remove head screws. Draw fork +3X, lift sensor card 0.60X off the two bearing seats, slide it +18Y, finish fork withdrawal +6X. Positive control shows why pulling fork straight through an installed card fails. Reverse to assemble.",
    }
    (P / "review/service.json").write_text(json.dumps(out, indent=2) + "\n")
    print(
        [
            (k, q["closest"], list(q["contacts"]))
            for k, q in proof.items()
            if "closest" in q
        ],
        tool,
        flush=True,
    )
    assert (
        straight["contacts"]
        and all(
            not q["contacts"] and q["continuous_lower_mm"] > 0
            for q in (first, second, third, last)
        )
        and all(not q["shaft_hits"] and not q["head_sweep_hits"] for q in tool.values())
    )


if __name__ == "__main__":
    report(Path(sys.argv[1]))
