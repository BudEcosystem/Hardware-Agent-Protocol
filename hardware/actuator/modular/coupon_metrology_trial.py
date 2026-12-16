"""Push instrument biases toward both sides of each proposed material acceptance boundary."""

from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json

from coupon_benchmark import synthesize
from coupon_fit import ERROR, OUT, fit, nominal_profiles


def trial(args):
    name, ei, modulus, sign = args
    # Bias all the readings together to expose errors that repeat measurements cannot average away.
    profile = nominal_profiles()["motor-long"]
    rows = synthesize(name, profile, ei, modulus, "nominal", 448)
    for r in rows:
        r["force_n"] += sign * (0.003 + 0.0015 * r["force_n"])
        r["centerline_sag_mm"] -= sign * 0.006
        r["span_mm"] += sign * 0.06
        r["nose_from_left_mm"] += sign * 0.03
        r["start_mm"] += sign * 0.07
    measured = {
        **profile,
        "radius_mm": profile["radius_mm"] - sign * 0.012,
        "section_mm": [(s, wall - sign * 0.018) for s, wall in profile["section_mm"]],
    }
    result = fit(measured, rows)
    return dict(
        specimen=name,
        true_ei_nmm2=ei,
        true_modulus_mpa=modulus,
        bias_direction=sign,
        point_inside_window=bool(
            4500 <= result["ei_nmm2"] <= 5500 and 6 <= result["modulus_mpa"] <= 10
        ),
        truth_inside_window=bool(4500 <= ei <= 5500 and 6 <= modulus <= 10),
        truth_inside_reported_bounds=bool(
            result["outer_ei_nmm2"][0] <= ei <= result["outer_ei_nmm2"][1]
            and result["outer_modulus_mpa"][0]
            <= modulus
            <= result["outer_modulus_mpa"][1]
        ),
        passes=result["passes_coupon_screen"],
        fit=result,
    )


def main():
    specimens = [
        ("central", 5000, 8),
        ("ei-low", 4480, 8),
        ("ei-high", 5520, 8),
        ("modulus-low", 5000, 5.98),
        ("modulus-high", 5000, 10.02),
    ]
    with ProcessPoolExecutor(4) as pool:
        rows = list(
            pool.map(trial, [(*s, sign) for s, sign in product(specimens, (-1, 1))])
        )
    report = dict(
        data_kind="synthetic systematic bias challenge",
        error_allocations=ERROR,
        unsafe_point_classifications=sum(
            r["point_inside_window"] and not r["truth_inside_window"] for r in rows
        ),
        out_of_range_accepted=sum(
            r["passes"] and not r["truth_inside_window"] for r in rows
        ),
        bounds_cover_truth=sum(r["truth_inside_reported_bounds"] for r in rows),
        trials=rows,
    )
    (OUT / "metrology-challenge.json").write_text(json.dumps(report, indent=2) + "\n")
    assert report["out_of_range_accepted"] == 0 and report["bounds_cover_truth"] == len(
        rows
    )
    assert all(r["passes"] for r in rows if r["specimen"] == "central")


if __name__ == "__main__":
    main()
