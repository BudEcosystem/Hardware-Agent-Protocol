"""Independently exercise a complete indexed period with both moving pulleys and the actual belt teeth."""

from pathlib import Path
import hashlib
import json
import math
from shapely.geometry import Polygon
from shapely.affinity import rotate
from layout import AXES, Drive, PITCH, profiles

P = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def flank_gap(gear, belt, origin, sign):
    lo, hi = 0.0, 3.0
    assert belt.intersects(rotate(gear, sign * hi, origin=origin))
    for _ in range(20):
        mid = (lo + hi) / 2
        if belt.intersects(rotate(gear, sign * mid, origin=origin)):
            hi = mid
        else:
            lo = mid
    return hi


def run():
    result = {}
    for axis in AXES:
        g = Drive(axis)
        count = 129
        minimum = 10.0
        contacts = []
        for i in range(count):
            phase = PITCH * i / (count - 1)
            outer, inner, pa, pb = profiles(g, phase)
            ring = Polygon(outer, [inner])
            assert ring.is_valid and len(inner) == g.loop * 20
            clearance = [ring.distance(Polygon(x)) for x in (pa, pb)]
            minimum = min(*clearance, minimum)
            assert min(clearance) > 0
            if i in (0, 32, 64, 96):
                vals = []
                for p, o in [(pa, (0, 0)), (pb, (g.C, 0))]:
                    geom = Polygon(p)
                    vals.append([flank_gap(geom, ring, o, k) for k in (-1.0, 1.0)])
                contacts.append(vals)
        # A belt material point follows ds at most 1+max_offset/min_radius. A
        # rotating pulley boundary moves tip/r per unit belt advance, including transitions.
        # Back envelope is independent of phase; bounding all inner-tooth vertices also
        # bounds their linked edges. Rigid tooth polygon has the corresponding radial bound.
        speed = (1 + max(abs(g.land - 0.7), abs(g.back)) / min(g.ri, g.r)) + g.tip / g.r
        allowance = speed * PITCH / (count - 1) / 2
        proof = minimum - allowance
        assert proof > 0.009
        free_length = g.L - (2 * g.C + g.teeth * PITCH)
        slack = free_length
        # Adjustable slot is outward for belt fitting, inward by 2 mm from the nominal
        # taut geometry. Intersect that range with each actual supplied loop tolerance.
        ylo = g.y - 2.0
        yhi = g.r + g.ri + 0.65

        def length_at_idler(y):
            if y >= g.r + g.ri:
                return 2 * g.C + g.teeth * PITCH
            lo, hi = 0.0, 0.9
            for _ in range(55):
                a = (lo + hi) / 2
                if g.for_angle(a)[0] > y:
                    lo = a
                else:
                    hi = a
            return g.for_angle((lo + hi) / 2)[2]

        # Corresponding minimum geometric installation slack if ±0.40 mm belt and
        # ±0.15 mm CD are chosen as a receiving/registration screen.
        screen_slack = free_length - 0.40 - 2 * 0.15
        max_extra = length_at_idler(ylo) - g.L
        assert screen_slack > 1.5 and max_extra > 0.70
        result[axis] = dict(
            study_parameters=g.axis,
            teeth_per_pulley=g.teeth,
            belt_teeth=g.loop,
            width_mm=4.0,
            pulley_face_mm=4.8,
            source_centres_mm=[g.o.tolist(), g.d.tolist()],
            centre_distance_mm=g.C,
            plane_z_mm=g.z,
            closed_pitch_length_mm=g.actual,
            pitch_closure_abs_mm=abs(g.actual - g.L),
            untensioned_fit_slack_mm=slack,
            receiving_scenario=dict(
                belt_length_plus_minus_mm=0.40,
                center_plus_minus_mm=0.15,
                minimum_loose_slack_mm=screen_slack,
                extra_length_absorbed_at_inner_slot_end_mm=max_extra,
            ),
            idler_world_xy_mm=g.idler.tolist(),
            slot_center_offset_range_mm=[ylo, yhi],
            nominal_idler_offset_mm=g.y,
            developed_pitch_mm=g.L,
            drive_wrap_deg=180 + math.degrees(g.angle),
            teeth_in_mesh_geometric=g.teeth * (math.pi + g.angle) / (2 * math.pi),
            idler_reverse_wrap_deg=2 * math.degrees(g.angle),
            actual_backside_idler_diameter_mm=19,
            free_span_mm=g.free,
            min_gap_at_129_paired_phases_mm=minimum,
            unsampled_relative_motion_bound_mm=allowance,
            continuous_neutral_phase_gap_mm=proof,
            blocked_independent_pulley_deg_minus_plus_at_four_phases=contacts,
            torque=dict(
                catalog_hold_gear_reference_Nmm=5.29,
                assumed_running_sensitivity_Nmm=3.39,
                strand_force_difference_at_5p29_N=5.29 / g.r,
                strand_force_difference_at_3p39_N=3.39 / g.r,
                assumed_friction_coefficient=0.2,
                normal_force_for_1p5x_5p29_Nmm_N=1.5 * 5.29 / (0.2 * g.knob_od / 2),
            ),
        )
    step = P / "cad/Stage-drive-first-article.step"
    (P / "review/motion.json").write_text(
        json.dumps(
            dict(
                step_sha256=digest(step),
                axes=result,
                model="Rigid formed geometric profile; reinforced belt and elastomer loaded deflection, slip, friction, actual radii and tolerances require two-axis fixture tests.",
            ),
            indent=2,
        )
        + "\n"
    )
    for axis, v in result.items():
        print(
            axis,
            v["drive_wrap_deg"],
            v["continuous_neutral_phase_gap_mm"],
            v["receiving_scenario"],
        )


if __name__ == "__main__":
    run()
