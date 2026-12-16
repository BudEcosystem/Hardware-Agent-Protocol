"""Reopened nominal fork, actual meshing, shop mismatch controls and upper/lower match-ground shape extremes."""

from pathlib import Path
import json
import math
import sys
import numpy as np
import fcl

P = Path(__file__).resolve().parent
A = P.parent
sys.path.insert(0, str(A))
import geometry as g
from fit import Part, gap
import service as old_service


def pose(obj, rot=0, z=0):
    a = math.radians(rot)
    c, s = math.cos(a), math.sin(a)
    obj.obj.setRotation(np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]]))
    obj.obj.setTranslation(np.array([0.0, 0.0, z]))


def hit(a, b):
    return bool(
        fcl.collide(a.obj, b.obj, fcl.CollisionRequest(), fcl.CollisionResult())
    )


def run(directory):
    n = np.load(directory / "core.npz")
    bodies = [
        Part(str(k), n["v" + str(i)], n["f" + str(i)]) for i, k in enumerate(n["names"])
    ]

    def get(k):
        return next(b for b in bodies if b.n == k)

    jaw = get(g.FORK_NAME)
    collar = get("Spindle | 02 Sliding D dog collar")
    gear = get("Service | 45T bronze idler with fixed dogs")
    sleeve = get("Spindle | 04 Keyed encoder and upper journal")
    trial = np.load(P / "cad/fork.npz")
    out = {}
    # Use the actual native collar and fixed gear at all three dog indexing alignments.
    aligned = []
    refused = []
    for a in (0, 120, 240):
        for off in (-0.65, 0, 0.65):
            tight = 999.0
            for z in np.linspace(0, 2.35, 189):
                pose(collar, a + off, z)
                tight = min(tight, gap(collar, gear))
            assert tight > 0.0063
            aligned.append([a + off, tight - 0.00625])
        for off in (-6, 6, 60):
            block = None
            for z in np.linspace(2.35, 0, 189):
                pose(collar, a + off, z)
                if hit(collar, gear):
                    block = float(z)
                    break
            assert block is not None and block > 0.95
            refused.append([a + off, block])
    out["aligned_dog_returns_and_continuous_clearance_mm"] = aligned
    out["misaligned_returns_and_first_intersection_mm"] = refused
    fixed = [
        p
        for p in bodies
        if p is not jaw
        and p is not collar
        and p is not gear
        and p.n
        not in ("Cartridge | Removable thumb cap", "Cartridge | M1.2 retaining screw")
    ]
    variants = {}
    for label, offset in (("low", -0.30), ("nominal", 0.010), ("high", 0.30)):
        fork = (
            jaw
            if label == "nominal"
            else Part(
                "actual extreme fork " + label, trial[label + "v"], trial[label + "f"]
            )
        )
        tight = 999.0
        pack = (999.0, "")
        # Match the represented collar to the chosen shoe centre. The actual non-jaw material (stem,
        # shutter) retains a single axial position; test the positional-bound alternatives explicitly.
        for z in (0.0, 1.175, 2.35):
            pose(fork, z=z)
            for ang in np.arange(0, 360.0001, 0.25):
                pose(collar, ang, z + offset)
                tight = min(tight, gap(collar, fork))
        # Geometry in the mated small-X switch/cap lands shows a retained intended
        # screw/face contact. All nonmating fixed parts must clear the translating fork.
        relevant = [
            p
            for p in fixed
            if np.all(p.hi >= fork.lo - [0.5, 0.5, 0.2])
            and np.all(p.lo <= fork.hi + [0.5, 0.5, 2.55])
        ]
        for z in np.linspace(-0.015, 2.365, 120):
            pose(fork, z=float(z))
            for p in relevant:
                d = gap(fork, p)
                if d < pack[0]:
                    pack = (d, p.n)
        pose(collar, z=2.35 + offset + 0.055 + 0.005 + 0.015 + 0.010 + 0.005)
        upper = gap(collar, sleeve)
        lower = tight - 2 * 5.60 * math.sin(math.radians(0.0625))
        assert lower > 0.020 and pack[0] > 0.0101 and upper > 0.048, (
            label,
            lower,
            pack,
            upper,
        )
        variants[label] = {
            "as_drawn_jaw_offset_mm": offset,
            "tessellated_centered_groove_minimum_mm": tight,
            "all_angle_interpolated_minimum_mm": lower,
            "closest_nonmating_fixed_mm": pack[0],
            "fixed_neighbor": pack[1],
            "all_axial_positions_bounds_mm": pack[0] - 0.0101,
            "fully_released_collar_to_upper_sleeve_at_high_signed_play_stack_mm": upper,
        }
    # A correctly aligned coarse assembly can still bottom against a fixed dog crest unless the new
    # face centre is matched. Shift the opposing gear only as a relative datum-error surrogate.
    pose(gear, z=0.28)
    pose(collar, z=0.055)
    control = hit(collar, gear)
    assert control
    pose(collar, z=0.28 + 0.010)
    recovered = gap(collar, gear)
    assert recovered > 0.035
    # The adverse root face distance is read from actual CAD as the minimum axial translation that
    # first causes hard contact, not the nearest tooth flanks (which also face tangentially).
    lo, hi = -0.006, 0.40
    for _ in range(23):
        mid = (lo + hi) / 2
        pose(collar, z=0.29 - mid)
        if hit(collar, gear):
            hi = mid
        else:
            lo = mid
    assert abs(hi - 0.120) < 0.001
    out.update(
        {
            "native_sha256": json.loads((P / "review/installed.json").read_text())[
                "native_sha256"
            ],
            "rotating_angular_step_deg": 0.25,
            "fork_geometry_variants": variants,
            "unaltered_collar_and_gear": True,
            "neutral_standard_fork_vs_high_coarse_datum_hard_contact": control,
            "matched_high_stop_root_travel_to_actual_face_contact_mm": hi,
            "scope": "The gross mismatch example is a relative crest/reference error, not an animation or instruction to move a journal. Nominal proof uses the reopened fork and donor dog meshes; extreme fork profiles are from the same independent STEP construction.",
        }
    )
    (P / "review/mechanical.json").write_text(json.dumps(out, indent=2) + "\n")
    old_service.P = P
    old_service.report(directory)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
