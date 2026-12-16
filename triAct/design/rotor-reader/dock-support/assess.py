"""Offline dimensional review for a technician. No device communication or commissioning authority."""

import argparse
import itertools
import json
import math
from pathlib import Path


ANGLES = tuple(range(0, 360, 45))
MOUNTS = tuple(range(1, 6))
GRID = tuple(itertools.product((-9, 0, 9), (-7, 0, 7)))
MARKS = tuple(itertools.product((-1, 1), repeat=2))  # x then y, --, -+, +-, ++
MARK_X, MARK_Y = 34.5, 9.5  # marks are 3 mm inboard on a 75 x 25 mm reference
GLASS_X, GLASS_Y = 37.5, 12.5
AMPLIFICATION = GLASS_X / MARK_X * GLASS_Y / MARK_Y


def scalar(v):
    if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v):
        raise ValueError("A finite numerical measurement is required")
    return float(v)


def vector(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("Two measured coordinates are required")
    return tuple(map(scalar, value))


def difference(a, b):
    return math.dist(a, b)


def virtual_corners(marks):
    if not isinstance(marks, list) or len(marks) != 4:
        raise ValueError("Four independent marker readings are required")
    measured = list(map(vector, marks))
    result = []
    for x, y in MARKS:
        w = [
            (1 + x * i * GLASS_X / MARK_X) * (1 + y * j * GLASS_Y / MARK_Y) / 4
            for i, j in MARKS
        ]
        result.append(tuple(sum(k * p[a] for k, p in zip(w, measured)) for a in (0, 1)))
    return result


def template():
    return dict(
        schema="Gemko-dock-support-survey/1",
        source="unmeasured",
        stand_id="",
        feature_id="",
        rail_section_and_bearings_evidence="",
        load_limit_authority="",
        fixed_datum_and_fixture_revision="",
        force_calibration="",
        displacement_calibration="",
        land_survey_and_full_travel_record="",
        fit_and_safety_checks="",
        approved_force_cap_N=None,
        u_force_N=None,
        u_point_um=None,
        u_travel_difference_mm=None,
        pin_diameter_min_mm=None,
        pin_diameter_max_mm=None,
        bush_diameter_min_mm=None,
        bush_diameter_max_mm=None,
        travel=[
            dict(nominal_mm=list(xy), glass_delta_mm=None, land_delta_mm=None)
            for xy in GRID
        ],
        mounts=[
            dict(
                mount=i,
                repeat_register_marks_um=None,
                directions=[
                    dict(
                        angle_deg=a,
                        yoke_force_N=None,
                        whole_force_N=None,
                        yoke_zero_xy_um=None,
                        yoke_loaded_xy_um=None,
                        yoke_unloaded_xy_um=None,
                        register_before_marks_um=None,
                        register_loaded_marks_um=None,
                        register_unloaded_marks_um=None,
                        joint_zero_xy_um=None,
                        joint_loaded_xy_um=None,
                    )
                    for a in ANGLES
                ],
            )
            for i in MOUNTS
        ],
    )


def assess(job):
    if job.get("schema") != "Gemko-dock-support-survey/1":
        raise ValueError("Unknown survey format")
    if job.get("source") not in ("physically_measured", "synthetic_test"):
        raise ValueError("Survey has no declared physical or synthetic source")
    for field in (
        "stand_id",
        "feature_id",
        "rail_section_and_bearings_evidence",
        "load_limit_authority",
        "fixed_datum_and_fixture_revision",
        "force_calibration",
        "displacement_calibration",
        "land_survey_and_full_travel_record",
        "fit_and_safety_checks",
    ):
        if not isinstance(job.get(field), str) or not job[field].strip():
            raise ValueError("Missing record for " + field)
    u_force = scalar(job["u_force_N"])
    u = scalar(job["u_point_um"])
    cap = scalar(job["approved_force_cap_N"])
    pin = scalar(job["pin_diameter_min_mm"])
    bush = scalar(job["bush_diameter_max_mm"])
    pinmax = scalar(job["pin_diameter_max_mm"])
    bushmin = scalar(job["bush_diameter_min_mm"])
    if (
        min(u, u_force) <= 0
        or cap <= 20
        or not (
            3.995 - 1e-10 <= pin <= pinmax <= 4.000
            and 4.025 <= bushmin <= bush <= 4.040 + 1e-10
        )
    ):
        raise ValueError(
            "Review the uncertainty bounds, authorized force ceiling and guarded pin/bore extrema"
        )
    # Independent bounds on both coordinates. Inputs are expanded, end-to-end bounds on one reading.
    same_diff = 2 * math.sqrt(2) * u
    absolute = AMPLIFICATION * math.sqrt(2) * u
    stats = dict(
        support_load_um=0.0,
        support_return_um=0.0,
        loaded_register_um=0.0,
        unloaded_register_um=0.0,
        remount_um=0.0,
    )
    travel_u = scalar(job["u_travel_difference_mm"])
    if travel_u <= 0 or [vector(r["nominal_mm"]) for r in job["travel"]] != list(GRID):
        raise ValueError(
            "Need both moving witnesses at the complete nine-pose field grid"
        )
    for row in job["travel"]:
        glass = vector(row["glass_delta_mm"])
        land = vector(row["land_delta_mm"])
        if (
            difference(glass, row["nominal_mm"]) > 0.15
            or difference(glass, land) + travel_u > 0.05
        ):
            raise ValueError(
                "XY motion or coincidence of proposed land with glass was not established"
            )
    stats.update(whole_elastic_um=0.0, joint_radial_um=0.0)
    repeat = []
    if [m["mount"] for m in job["mounts"]] != list(MOUNTS):
        raise ValueError("Need five ordered, independently removed and reseated mounts")
    for m in job["mounts"]:
        repeat.append(virtual_corners(m["repeat_register_marks_um"]))
        if [r["angle_deg"] for r in m["directions"]] != list(ANGLES):
            raise ValueError(
                "Each mount requires eight separate signed planar load directions"
            )
        for row in m["directions"]:
            for name in ("yoke_force_N", "whole_force_N"):
                f = scalar(row[name])
                if f - u_force < 20 - 1e-9 or f + u_force > cap + 1e-9:
                    raise ValueError(
                        "A proof force does not cover 20 N or exceeds the approved ceiling"
                    )
            z = vector(row["yoke_zero_xy_um"])
            for name, metric in (
                ("yoke_loaded_xy_um", "support_load_um"),
                ("yoke_unloaded_xy_um", "support_return_um"),
            ):
                stats[metric] = max(
                    stats[metric], difference(vector(row[name]), z) + same_diff
                )
            before = virtual_corners(row["register_before_marks_um"])
            loaded = virtual_corners(row["register_loaded_marks_um"])
            joint_zero = vector(row["joint_zero_xy_um"])
            joint_loaded = vector(row["joint_loaded_xy_um"])
            stats["joint_radial_um"] = max(
                stats["joint_radial_um"],
                math.hypot(*joint_zero) + math.sqrt(2) * u,
                math.hypot(*joint_loaded) + math.sqrt(2) * u,
            )
            joint_step = tuple(b - a for a, b in zip(joint_zero, joint_loaded))
            for zero, read in zip(before, loaded):
                residual = tuple(b - a - j for a, b, j in zip(zero, read, joint_step))
                stats["whole_elastic_um"] = max(
                    stats["whole_elastic_um"],
                    math.hypot(*residual) + 2 * absolute + same_diff,
                )
            for name, metric in (
                ("register_before_marks_um", "unloaded_register_um"),
                ("register_loaded_marks_um", "loaded_register_um"),
                ("register_unloaded_marks_um", "unloaded_register_um"),
            ):
                corners = virtual_corners(row[name])
                stats[metric] = max(
                    stats[metric], max(math.hypot(*p) for p in corners) + absolute
                )
    stats["remount_um"] = max(
        max(difference(x, y) for x, y in zip(a, b)) + 2 * absolute
        for a, b in itertools.combinations(repeat, 2)
    )
    thresholds = {
        "support_load_um": 9.0,
        "support_return_um": 8.0,
        "loaded_register_um": 40.0,
        "unloaded_register_um": 40.0,
        "remount_um": 8.0,
    }
    radial = (bush - pin) * 500
    thresholds.update(whole_elastic_um=9.0, joint_radial_um=22.5)
    fair = (
        max(radial, stats["joint_radial_um"])
        + max(stats["support_load_um"], stats["whole_elastic_um"])
        + stats["remount_um"]
    )
    faults = [k for k, v in thresholds.items() if stats[k] > v + 1e-9]
    if fair > 40 + 1e-9:
        faults.append("composed_radial_bound_um")
    return dict(
        source=job["source"],
        dimensional_samples_within_limits=not faults,
        failed=faults,
        maxima_um=stats,
        limits_um=thresholds,
        worst_pin_radial_um=radial,
        composed_radial_bound_um=fair,
        individual_reading_uncertainty_um_per_axis=u,
        mark_to_corner_uncertainty_multiplier=AMPLIFICATION,
        mounts=len(repeat),
        signed_load_cases_per_phase=40,
        scope="Offline horizontal, static, qualified force directions only. No motion authorization; evidence provenance, surface traceability and guarded fit limits require independent technician review.",
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    sub.add_parser("template")
    check = sub.add_parser("check")
    check.add_argument("input", type=Path)
    opt = cli.parse_args()
    if opt.mode == "template":
        print(json.dumps(template(), indent=2))
        return 0
    try:
        result = assess(json.loads(opt.input.read_text()))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(
            json.dumps(
                {
                    "dimensional_samples_within_limits": False,
                    "missing_or_invalid": str(e),
                }
            )
        )
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["dimensional_samples_within_limits"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
