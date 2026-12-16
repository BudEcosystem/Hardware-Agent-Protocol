"""Generate blinded synthetic coupon observations with an independent nonlinear gravity-loaded beam."""

import csv
import json

import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.optimize import brentq

from coupon_fit import (
    OUT,
    ERROR,
    FIELDS,
    analyze,
    nominal_profiles,
    read_rows,
    schedule,
)


def response(
    profile, stage, span, start, a, displacement, ei, modulus, *, return_curve=False
):
    # Image coordinates use downwards positive Y. Recover curvature from statics,
    # then rotate the tangent in the vertical plane and integrate the actual slope.
    x = np.linspace(0, span, 401)
    radius = profile["radius_mm"]
    section = np.array(profile["section_mm"])
    h = np.interp(start + x, *section.T) if stage == "sleeved" else np.zeros_like(x)
    wall_area = np.pi * ((radius + h) ** 2 - radius**2)
    stiffness = ei + modulus * np.pi / 4 * ((radius + h) ** 4 - radius**4)
    weight = 9.81 * (
        dict(motor=0.23, feedback=0.13)[profile["wire"]] / 1000 + 1150e-9 * wall_area
    )
    weight_sum = cumulative_trapezoid(weight, x, initial=0)
    weight_moment = cumulative_trapezoid(x * weight, x, initial=0)

    def drop(force):
        left = force * (span - a) / span + weight_sum[-1] - weight_moment[-1] / span
        moment = (
            left * x - force * np.maximum(x - a, 0) - x * weight_sum + weight_moment
        )
        rotation = cumulative_trapezoid(-moment / stiffness, x, initial=0)

        def ordinate(initial, stop=False):
            sin = initial + rotation
            slope = sin / np.sqrt(1 - sin**2)
            if stop:
                return np.interp(a, x, cumulative_trapezoid(slope, x, initial=0))
            return np.trapezoid(slope, x) - (h[0] - h[-1])

        initial = brentq(ordinate, -0.99 - rotation.min(), 0.99 - rotation.max())
        if want_curve:
            sin = initial + rotation
            curve = cumulative_trapezoid(sin / np.sqrt(1 - sin**2), x, initial=0)
            return x, curve
        return ordinate(initial, True)

    want_curve = False
    zero = drop(0)
    # Guess from a small known force. The roots use only the independent forward solution.
    f0 = 0.1
    upper = 1.3 * f0 * displacement / (drop(f0) - zero)
    force = brentq(lambda f: drop(f) - zero - displacement, 0, upper)
    # Absolute centreline sag from the chord through the actual two loaded contacts.
    if return_curve:
        want_curve = True
        return drop(force)
    return force, drop(force) - (h[0] - h[-1]) * a / span


def synthesize(name, profile, ei, modulus, mode, seed):
    rng = np.random.default_rng(seed)
    rows = []
    for setup, _ in schedule(profile):
        stage, L, start, d = [
            setup[k] for k in ("stage", "span_mm", "start_mm", "travel_mm")
        ]
        # A finite roller puts the contact inward as the sample bends. Record the observed
        # effective span. The true and observed contact locations differ by camera error.
        shift = 3 * d / L * (7 + profile["radius_mm"])
        span = L - 2 * shift
        start = start + shift
        a = span / 2 + 0.07
        for clock in (0, 90):
            for direction in ("loading", "unloading"):
                factor = 1.0
                if mode == "clock" and clock == 90:
                    factor = 0.74
                if mode == "loop" and direction == "unloading":
                    factor = 0.75
                if mode == "lip-slip" and stage == "sleeved" and L == 60 and d >= 1.6:
                    factor = 0.5
                base, sag = response(
                    profile,
                    stage,
                    span,
                    start,
                    a,
                    d,
                    ei * (factor if mode != "lip-slip" else 1),
                    modulus * factor,
                )
                for repeat in (1, 2):
                    rows.append(
                        dict(
                            specimen=name,
                            stage=stage,
                            clock_deg=clock,
                            direction=direction,
                            repeat=repeat,
                            span_mm=round(span + 0.025 + rng.normal(0, 0.012), 4),
                            start_mm=round(start - 0.044 + rng.normal(0, 0.017), 4),
                            nose_from_left_mm=round(
                                a + 0.015 + rng.normal(0, 0.009), 4
                            ),
                            displacement_mm=round(d + 0.002 + rng.normal(0, 0.002), 5),
                            centerline_sag_mm=round(
                                sag + 0.002 + rng.normal(0, 0.002), 5
                            ),
                            force_n=round(
                                base * (1 + 0.0016) + 0.0008 + rng.normal(0, 0.001), 6
                            ),
                        )
                    )
    return rows


def main():
    OUT.mkdir(exist_ok=True)
    profiles = nominal_profiles()
    truth = {
        "motor-short": (4920, 8.2),
        "feedback-short": (4890, 8.1),
        "motor-long": (5050, 7.9),
        "feedback-long": (5100, 7.8),
    }
    controls = {
        "soft-cable": ("motor-short", 3800, 8, "nominal"),
        "soft-sleeve": ("feedback-long", 5100, 4.5, "nominal"),
        "directional-jacket": ("motor-long", 5050, 7.9, "clock"),
        "hysteretic-coupon": ("feedback-short", 4890, 8.1, "loop"),
        "tip-slip": ("motor-long", 5050, 7.9, "lip-slip"),
    }
    rows = []
    for j, (name, (ei, m)) in enumerate(truth.items()):
        rows.extend(synthesize(name, profiles[name], ei, m, "nominal", 190 + j))
    for j, (name, (section, ei, m, mode)) in enumerate(controls.items()):
        profiles[name] = profiles[section]
        rows.extend(synthesize(name, profiles[name], ei, m, mode, 300 + j))
    (OUT / "synthetic-profiles.json").write_text(json.dumps(profiles, indent=2) + "\n")
    with (OUT / "synthetic-readings.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    # This is the same entry point used for imported measurements. The fitted data contain
    # specimen identity, measured dimensions and instrument readings only.
    results = analyze(profiles, read_rows(OUT / "synthetic-readings.csv"))
    (OUT / "synthetic-fits.json").write_text(
        json.dumps(results, indent=2, allow_nan=False) + "\n"
    )
    grading = {}
    for name, r in results.items():
        valid = name in truth
        expected = truth[name] if valid else controls[name][1:3]
        grading[name] = dict(
            true_ei_nmm2=expected[0],
            true_modulus_mpa=expected[1],
            injected_condition="nominal" if valid else controls[name][-1],
            expected_pass=valid,
            classified_correctly=valid == r["passes_coupon_screen"],
            truth_in_bounds=(
                r["outer_ei_nmm2"][0] <= expected[0] <= r["outer_ei_nmm2"][1]
                and r["outer_modulus_mpa"][0]
                <= expected[1]
                <= r["outer_modulus_mpa"][1]
            )
            if valid
            else None,
        )
    report = dict(
        data_kind="synthetic",
        measurement_count=len(rows),
        instrument_error_allocations=ERROR,
        grading=grading,
    )
    (OUT / "benchmark.json").write_text(json.dumps(report, indent=2) + "\n")
    assert all(
        v["classified_correctly"] and v["truth_in_bounds"] is not False
        for v in grading.values()
    ), grading


if __name__ == "__main__":
    main()
