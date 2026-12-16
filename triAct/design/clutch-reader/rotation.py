"""Confirm seated dog phases, nine deliberate misses, free manual shaft rotation and fork return."""

from pathlib import Path
import json
import math
import sys
import fcl
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from fit import Part, gap
import geometry as g


def run(directory):
    d = np.load(directory / "core.npz")
    parts = {
        str(n): Part(str(n), d["v" + str(i)], d["f" + str(i)])
        for i, n in enumerate(d["names"])
    }
    collar = parts["Spindle | 02 Sliding D dog collar"]
    idler = parts["Service | 45T bronze idler with fixed dogs"]
    fork = parts[g.FORK_NAME]

    def pose(p, angle, lift):
        a = math.radians(angle)
        cr, sr = math.cos(a), math.sin(a)
        p.obj.setRotation(np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1.0]]))
        p.obj.setTranslation(np.array([0.0, 0.0, lift]))

    def hit(a, b):
        return bool(
            fcl.collide(a.obj, b.obj, fcl.CollisionRequest(), fcl.CollisionResult())
        )

    aligned = []
    blocked = []
    for phase in (0, 120, 240):
        for delta in (-0.65, 0, 0.65):
            smallest = 999.0
            for z in np.linspace(0, 2.35, 189):
                pose(collar, phase + delta, z)
                smallest = min(smallest, gap(collar, idler))
            assert smallest > 0.0063, (phase, delta, smallest)
            aligned.append(
                {
                    "phase_deg": phase + delta,
                    "swept_clearance_lower_mm": smallest - 0.00625,
                }
            )
        for error in (-6.0, 6.0, 60.0):
            margin = None
            for z in np.linspace(2.35, 0, 189):
                pose(collar, phase + error, z)
                if hit(collar, idler):
                    margin = float(z)
                    break
            assert margin is not None and margin > 0.95
            blocked.append(
                {
                    "phase_deg": phase + error,
                    "first_intersection_on_return_collar_lift_mm": margin,
                }
            )
    # Pose the full fork with the hand control, and allow the native collar to rotate relative to it.
    minimum = 999
    for z in (0, 1.175, 2.35):
        pose(fork, 0, z)
        for a in range(361):
            pose(collar, a, z)
            minimum = min(minimum, gap(collar, fork))
    # Between adjacent integer angles the maximum possible motion is half a degree at R5.60.
    lower = minimum - 2 * 5.60 * math.sin(math.radians(0.25))
    assert lower > 0
    minimum_free = 999.0
    for a in range(361):
        pose(collar, a, 2.35)
        minimum_free = min(minimum_free, gap(collar, idler))
    assert minimum_free > 1.149
    out = {
        "native_sha256": json.loads((P / "review/installed.json").read_text())[
            "native_sha256"
        ],
        "aligned_return_lift_checks": aligned,
        "misaligned_blocked_return_checks": blocked,
        "fork_to_rotating_collar_samples": 3 * 361,
        "all_angles_fork_to_collar_lower_mm": lower,
        "unloaded_disengaged_collar_to_idler_sample_minimum_mm": minimum_free,
        "max_native_radius_angular_cover_mm": 5.6,
        "scope": "Unloaded aligned manual operation. Real return requires driver isolation, hand alignment and a verified engagement witness.",
    }
    (P / "review/dog-return.json").write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
