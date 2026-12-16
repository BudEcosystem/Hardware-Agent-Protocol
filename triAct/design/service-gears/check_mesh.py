"""Compute clearance, contact and bound on backlash from the reopened gear sections."""

from hashlib import sha256
import json
import math
from pathlib import Path
import numpy as np
from shapely import LineString, Polygon, get_parts, polygonize
from shapely.affinity import affine_transform
from tooth import PIN, IDLER, M, ALPHA, A0, LOSS

R = Path(__file__).resolve().parent / "review"


def h(p):
    return sha256(p.read_bytes()).hexdigest()


def exterior(s, center):
    # Slice Blender triangles, snap endpoint noise at <0.02 micrometres and
    # reconstruct the *individual* nested rings before selecting the exterior.
    lines = [
        LineString(np.round(seg - center, 5))
        for seg in s
        if np.linalg.norm(seg[0] - seg[1]) > 2e-5
    ]
    polys = list(get_parts(polygonize(lines)))
    assert polys, "open transverse section"
    p = max(polys, key=lambda p: p.area)
    return np.array(p.exterior.coords)


def transform(p, t, dx):
    c = math.cos(t)
    s = math.sin(t)
    return affine_transform(p, [c, -s, s, c, dx, 0])


def profile_metrics(edge, g):
    p = Polygon(edge)
    theor = Polygon(g.outline(81))
    # symmetric Hausdorff of the imported tesselation and high-resolution
    # analytical tool envelope. It includes base transition, tips and roots.
    haus = p.exterior.hausdorff_distance(theor.exterior)
    assert haus < 0.005, (g.teeth, haus)
    # Verify each tooth is present; periodic analytical comparison also
    # catches tooth phase, profile or unintended eccentricity.
    sector = np.floor(
        (np.arctan2(edge[:, 1], edge[:, 0]) + math.pi / g.teeth)
        % (2 * math.pi)
        * g.teeth
        / (2 * math.pi)
    ).astype(int)
    tip = np.linalg.norm(edge, axis=1)
    peaks = [tip[sector == i].max() for i in range(g.teeth)]
    assert max(abs(np.array(peaks) - g.tip)) < 0.001
    return {
        "teeth": g.teeth,
        "native_to_theory_hausdorff_mm": haus,
        "min_tip_radius_mm": min(peaks),
        "max_tip_radius_mm": max(peaks),
    }


def witness(one, two, centre):
    samples = []
    for t in np.linspace(0, math.tau / PIN.teeth, 25):
        p = transform(one, t, -centre)
        r = -t * PIN.teeth / IDLER.teeth
        rest = transform(two, r, 0)
        assert not p.intersects(rest), (centre, t)
        limits = []
        for sense in (-1, 1):
            lo, hi = 0.0, 0.025
            assert p.intersects(transform(two, r + sense * hi, 0)), (
                "positive bind control failed"
            )
            for _ in range(15):
                mid = (lo + hi) / 2
                if p.intersects(transform(two, r + sense * mid, 0)):
                    hi = mid
                else:
                    lo = mid
            limits.append((lo + hi) / 2)
        samples.append([p.distance(rest), sum(limits) * IDLER.r * centre / A0])
    return {
        "centre_mm": centre,
        "tooth_phases": len(samples),
        "native_free_centered_min_gap_mm": min(row[0] for row in samples),
        "native_circumferential_lost_motion_at_operating_pitch_mm": [
            min(row[1] for row in samples),
            max(row[1] for row in samples),
        ],
        "opposite_flank_contact_and_bind_witnesses": 2 * len(samples),
    }


def tolerance(centre):
    # Separate geometric lash and two independent flank-error contributions
    # for each direction. Each member gets ±0.010 pitch-circle thickness
    # and ±0.005 normal deviation of either working flank.
    aw = math.acos((PIN.base + IDLER.base) / centre)
    rw = centre / A0

    def inv(a):
        return math.tan(a) - a

    jt = rw * (2 * LOSS + 2 * A0 * (inv(aw) - inv(ALPHA)))
    uncertainty = rw * 0.020 + 0.020 / math.cos(aw)
    ratio = (
        sum(math.sqrt((g.tip - 0.01) ** 2 - g.base**2) for g in (PIN, IDLER))
        - centre * math.sin(aw)
    ) / (math.pi * M * math.cos(ALPHA))
    root = min(
        centre - (a.tip + b.root + 0.01) for a, b in ((PIN, IDLER), (IDLER, PIN))
    )
    starts = []
    for g, other in ((PIN, IDLER), (IDLER, PIN)):
        trans = np.linalg.norm(g.flank()[0][-1])
        # Distance along the line of action to start of working contact from
        # cutter-generated transition. Max tip is the drawing dimension.
        starts.append(
            centre * math.sin(aw)
            - math.sqrt(other.tip**2 - other.base**2)
            - math.sqrt(trans**2 - g.base**2)
        )
    assert min(jt - uncertainty, ratio - 1, root, *starts) > 0, (
        centre,
        jt,
        ratio,
        root,
        starts,
    )
    return dict(
        effective_centre_mm=centre,
        operating_pressure_deg=math.degrees(aw),
        theoretical_lash_mm=jt,
        loaded_thickness_and_profile_envelope_lash_mm=[
            jt - uncertainty,
            jt + uncertainty,
        ],
        contact_ratio_min=ratio,
        tip_root_mm_min=root,
        line_of_action_active_start_reserve_mm=starts,
    )


def main():
    native = json.loads((R / "native-check.json").read_text())
    assert native["sha256"] == h(R / "gear-cartridge.blend")
    assert native["native_section_sha256"] == h(R / "native-sections.npz")
    bits = np.load(R / "native-sections.npz")
    e = [
        exterior(bits[n], np.array(o))
        for n, o in [("pinion", [-15.5, 0]), ("idler", [0, 0])]
    ]
    checks = [profile_metrics(edge, g) for edge, g in zip(e, (PIN, IDLER))]
    clearance = [
        witness(Polygon(e[0]), Polygon(e[1]), c) for c in (15.44, 15.50, 15.56)
    ]
    budget = [tolerance(c) for c in (15.44, 15.50, 15.56)]
    for a, b in zip(clearance, budget):
        assert (
            max(
                abs(x - b["theoretical_lash_mm"])
                for x in a["native_circumferential_lost_motion_at_operating_pitch_mm"]
            )
            < 0.006
        ), (a, b)
    out = {
        "native": native,
        "step_reimport": json.loads((R / "step-check.json").read_text()),
        "assembly": json.loads((R / "service-check.json").read_text()),
        "profiles": checks,
        "native_mesh": clearance,
        "manufacturing_corners": budget,
        "effective_centre_allowances_radial_mm": {
            "location": 0.020,
            "journal_max_radial_float": 0.020,
            "pinion_mounted_eccentricity": 0.007,
            "idler_pitch_eccentricity": 0.007,
            "thermal_and_remaining": 0.006,
        },
        "limits": "Metallic nominal tooth meshes, measured contact band and mechanical envelope. Flank stress, motor pullout, clamp endurance, wear, friction and seating require a physical first article.",
    }
    (R / "fit.json").write_text(json.dumps(out, indent=2) + "\n")
    print(
        json.dumps(
            {"profiles": checks, "meshes": clearance, "corners": budget}, indent=2
        )
    )


if __name__ == "__main__":
    main()
