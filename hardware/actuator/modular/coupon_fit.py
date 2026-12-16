"""Infer effective cable EI and sleeve modulus from tared three-point force and optical travel."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.optimize import brentq, least_squares

from harness_sleeve import LONG, ORIGINAL

OUT = Path(__file__).resolve().parent / "generated/motor-harness/coupon-bench"
# Test stand allocations, expressed as absolute bounds after calibration and tare.
ERROR = dict(
    force_n=0.008,
    force_fraction=0.004,
    sag_mm=0.015,
    mass_fraction=0.02,
    span_mm=0.15,
    station_mm=0.2,
    nose_position_mm=0.12,
    radius_mm=0.03,
    wall_mm=0.035,
)
FIELDS = (
    "specimen",
    "stage",
    "clock_deg",
    "direction",
    "repeat",
    "span_mm",
    "start_mm",
    "nose_from_left_mm",
    "displacement_mm",
    "centerline_sag_mm",
    "force_n",
)
WINDOW = ((4500.0, 5500.0), (6.0, 10.0))
# Composite midpoint quadrature is split at the load point and taper transitions below.
COUNT = 36


def schedule(profile):
    size = profile["section_mm"][-1][0]
    for span, kind in [(100, "fit"), (80, "fit"), (60, "holdout")]:
        for stage, start in [("bare", 8), ("sleeved", 8), ("sleeved", size - span - 5)]:
            for displacement in (0.8, 1.6, 2.4):
                yield (
                    dict(
                        stage=stage,
                        span_mm=span,
                        start_mm=start,
                        travel_mm=displacement,
                    ),
                    kind,
                )


def nominal_profiles():
    profiles = {}
    for wire, radius in (("motor", 6), ("feedback", 5)):
        for name, sleeve in (("short", ORIGINAL), ("long", LONG)):
            profiles[wire + "-" + name] = dict(
                wire=wire,
                radius_mm=radius,
                section_mm=list(sleeve.section),
                cable_kg_m={"motor": 0.23, "feedback": 0.13}[wire],
                sleeve_density_kg_m3=1150,
            )
    return profiles


def read_rows(file):
    with Path(file).open(newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("incorrect force and optical displacement CSV header")
        rows = []
        for raw in reader:
            row = {
                k: raw[k] if k in ("specimen", "stage", "direction") else float(raw[k])
                for k in FIELDS
            }
            if not all(np.isfinite(v) for v in row.values() if isinstance(v, float)):
                raise ValueError("non-finite bench reading")
            rows.append(row)
    return rows


def validate(profile, rows):
    section = np.asarray(profile["section_mm"], dtype=float)
    if (
        section.shape != (3, 2)
        or not np.isfinite(section).all()
        or section[0, 0] != 0
        or np.any(np.diff(section[:, 0]) <= 0)
        or np.any(np.diff(section[:, 1]) > 0)
        or min(section[:, 1]) <= ERROR["wall_mm"]
    ):
        raise ValueError(
            "measure a positive, monotonically tapered three-station sleeve"
        )
    if (
        not np.isfinite(profile["radius_mm"])
        or profile["radius_mm"] <= ERROR["radius_mm"]
    ):
        raise ValueError("missing measured cable radius")
    if not all(
        np.isfinite(profile[key]) and profile[key] > 0
        for key in ("cable_kg_m", "sleeve_density_kg_m3")
    ):
        raise ValueError("invalid measured distributed mass")
    # Reserve the 60 mm span before fitting. A full factorial prevents a missing
    # loading direction or jacket clock from disappearing into the pooled estimate.
    expected = {
        (s["stage"], s["span_mm"], s["start_mm"], s["travel_mm"], c, d, n)
        for s, _ in schedule(profile)
        for c in (0, 90)
        for d in ("loading", "unloading")
        for n in (1, 2)
    }
    seen = set()
    for r in rows:
        spans = [
            s
            for s, _ in schedule(profile)
            if r["stage"] == s["stage"]
            and abs(r["span_mm"] - s["span_mm"]) < 7
            and abs(r["start_mm"] - s["start_mm"]) < 3.4
            and abs(r["displacement_mm"] - s["travel_mm"]) < 0.2
        ]
        if (
            len(spans) != 1
            or abs(r["nose_from_left_mm"] - r["span_mm"] / 2) > 0.5
            or r["force_n"] <= 0
        ):
            raise ValueError("measurement outside fixture schedule")
        s = spans[0]
        key = (
            s["stage"],
            s["span_mm"],
            s["start_mm"],
            s["travel_mm"],
            r["clock_deg"],
            r["direction"],
            r["repeat"],
        )
        if key in seen:
            raise ValueError("duplicate coupon reading")
        seen.add(key)
    if seen != expected:
        raise ValueError("incomplete specimen, repeat, clock or loading direction")


class Bend:
    def __init__(self, profile, rows):
        self.y = np.array([r["force_n"] for r in rows])
        self.uy = ERROR["force_n"] + self.y * ERROR["force_fraction"]
        self.bare = np.array([r["stage"] == "bare" for r in rows])
        self.train = np.array([r["span_mm"] > 70 for r in rows])
        r = profile["radius_mm"]
        sc = np.array(profile["section_mm"]).T
        data = [[], [], []]
        for row in rows:
            L = row["span_mm"]
            start = row["start_mm"]
            a = row["nose_from_left_mm"]
            # Local bending moment per unit nose force in span-normalized coordinates.
            cuts = np.unique(np.clip([0, 1, a / L, *((sc[0] - start) / L)], 0, 1))
            vec = np.concatenate(
                [np.linspace(lo, hi, COUNT + 1)[:-1] for lo, hi in zip(cuts, cuts[1:])]
            )
            w = np.diff(np.r_[vec, 1])
            u = vec + w / 2

            def m(tau):
                return np.minimum((1 - tau) * u, tau * (1 - u))

            for variant, slot in zip((0, -1, 1), data):
                # variant -1 minimizes predicted force with high compliance and low travel.
                sag = row["centerline_sag_mm"] + variant * ERROR["sag_mm"]
                length = L - variant * ERROR["span_mm"]
                tlo = (a - ERROR["nose_position_mm"]) / (L + ERROR["span_mm"])
                thi = (a + ERROR["nose_position_mm"]) / (L - ERROR["span_mm"])
                moment = (
                    m(a / L)
                    if not variant
                    else (
                        m(np.clip(u, tlo, thi))
                        if variant < 0
                        else np.minimum(m(tlo), m(thi))
                    )
                )
                station = start - variant * ERROR["station_mm"] + u * length
                wall = np.interp(station, *sc) + variant * ERROR["wall_mm"]
                radial = r + variant * ERROR["radius_mm"]
                section = (
                    np.pi / 4 * ((radial + wall) ** 4 - radial**4)
                    if row["stage"] == "sleeved"
                    else np.zeros_like(u)
                )
                # Gravity deflection via virtual work at the loaded contact geometry.
                # Bound mass on the opposite side from bending stiffness in each force bound.
                rm = r - variant * ERROR["radius_mm"]
                wm = (
                    np.interp(
                        start
                        + variant * ERROR["station_mm"]
                        + u * (L + variant * ERROR["span_mm"]),
                        *sc,
                    )
                    - variant * ERROR["wall_mm"]
                )
                annulus = (
                    np.pi * ((rm + wm) ** 2 - rm**2)
                    if row["stage"] == "sleeved"
                    else 0.0
                )
                load = (
                    9.81
                    * (1 - variant * ERROR["mass_fraction"])
                    * (
                        profile["cable_kg_m"] / 1000
                        + profile["sleeve_density_kg_m3"] * 1e-9 * annulus
                    )
                )
                green = np.minimum.outer(u, u) * (1 - np.maximum.outer(u, u))
                gravity = length**4 * w * moment * (green @ (w * load))
                slot.append((length**3 * w * moment**2, section, gravity, sag))
        # Different breakpoints change element count. Zero quadrature weights pad only the unused tail.
        self.cases = []
        for slot in data:
            width = max(len(v[0]) for v in slot)
            weight, area, gravity = (
                np.array([np.pad(v[index], (0, width - len(v[index]))) for v in slot])
                for index in (0, 1, 2)
            )
            self.cases.append((weight, area, gravity, np.array([v[3] for v in slot])))

    def force(self, ei, modulus, case=0):
        w, area, gravity, sag = self.cases[case]
        stiffness = ei + modulus * area
        return (sag - np.sum(gravity / stiffness, axis=1)) / np.sum(
            w / stiffness, axis=1
        )


def fit(profile, rows):
    validate(profile, rows)
    beam = Bend(profile, rows)
    train, bare = beam.train, beam.bare

    def residual(x):
        return ((beam.force(*x) - beam.y) / beam.uy)[train]

    sol = least_squares(
        residual, [5000, 8], bounds=([100, 0.1], [50000, 100]), x_scale=[5000, 8]
    )
    if not sol.success:
        raise ValueError("coupon parameter fit failed")
    ei, modulus = sol.x
    # A uniform bare coupon gives an exact scale in EI and a conservative common interval.
    b = train & bare

    def bare_limit(case, observed):
        low = beam.force(1000, 0, case)
        slope = (beam.force(5000, 0, case) - low) / 4000
        return 1000 + (observed - low) / slope

    eil = max(bare_limit(2, beam.y - beam.uy)[b])
    eih = min(bare_limit(1, beam.y + beam.uy)[b])
    s = train & ~bare

    def lower_modulus(x):
        return min((beam.force(eih, x, 2) - beam.y + beam.uy)[s])

    def upper_modulus(x):
        return max((beam.force(eil, x, 1) - beam.y - beam.uy)[s])

    def crossing(fn):
        if fn(0) >= 0:
            return 0.0
        if fn(100) <= 0:
            return 100.0
        return brentq(fn, 0, 100)

    ml, mh = crossing(lower_modulus), crossing(upper_modulus)
    lo, hi = beam.force(ei, modulus, 1), beam.force(ei, modulus, 2)
    observed = beam.y
    within = (lo <= observed + beam.uy) & (hi >= observed - beam.uy)
    checks = dict(
        fit_consistency=bool(within[train].all()),
        withheld_prediction=bool(within[~train].all()),
        feasible_interval=bool(eil <= eih and ml <= mh),
        studied_stock_range=bool(
            WINDOW[0][0] <= eil <= eih <= WINDOW[0][1]
            and WINDOW[1][0] <= ml <= mh <= WINDOW[1][1]
        ),
    )
    scaled = sol.jac * np.array([ei, modulus])
    ix = int(np.argmax(np.maximum(lo - observed - beam.uy, observed - beam.uy - hi)))
    return dict(
        ei_nmm2=ei,
        modulus_mpa=modulus,
        outer_ei_nmm2=[eil, eih],
        outer_modulus_mpa=[ml, mh],
        normalized_jacobian_condition=float(np.linalg.cond(scaled)),
        fit_count=int(train.sum()),
        withheld_count=int((~train).sum()),
        withheld_rmse_n=float(
            np.sqrt(np.mean((beam.force(ei, modulus)[~train] - observed[~train]) ** 2))
        ),
        outside_fit=int(np.count_nonzero(~within & train)),
        outside_withheld=int(np.count_nonzero(~within & ~train)),
        worst_observation=rows[ix],
        checks=checks,
        passes_coupon_screen=all(checks.values()),
    )


def analyze(profiles, rows):
    if set(profiles) != {r["specimen"] for r in rows}:
        raise ValueError("specimen manifest and readings differ")
    return {
        name: fit(p, [r for r in rows if r["specimen"] == name])
        for name, p in profiles.items()
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("readings", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    results = analyze(json.loads(args.profiles.read_text()), read_rows(args.readings))
    args.out.write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")
    raise SystemExit(
        0 if all(v["passes_coupon_screen"] for v in results.values()) else 1
    )
