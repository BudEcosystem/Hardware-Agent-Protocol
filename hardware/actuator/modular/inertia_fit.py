"""Estimate effective output-side joint inertia from signed current and independent output angles."""

import argparse
import csv
import gzip
import json
from collections import defaultdict
from itertools import product
from pathlib import Path

import numpy as np

from kit import REFLECTED_KGM2, ROOT

OUT = ROOT / "generated/inertia-bench"
COLUMNS = (
    "station_mm",
    "amplitude_deg",
    "period_samples",
    "time_ns",
    "angle_deg",
    "current_a",
)


def records(path):
    open_file = gzip.open if path.suffix == ".gz" else open
    groups = defaultdict(list)
    with open_file(path, "rt", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"expected {','.join(COLUMNS)}")
        for row in reader:
            station, amplitude, period, time, q, i = (row[k] for k in COLUMNS)
            groups[int(station), float(amplitude), int(period)].append(
                (int(time), float(q), float(i))
            )
    return groups


def harmonic(rows, period, amplitude, cal):
    data = np.array(rows, dtype=float)
    n = len(data)
    dt = cal["sample_interval_ns"]
    if (
        n < 4 * period
        or n % period
        or not np.isfinite(data).all()
        or np.max(abs((data[:, 0] - data[0, 0]) - np.arange(n) * dt)) > dt * 0.01
    ):
        raise ValueError("missing, irregular or nonfinite synchronized samples")
    phase = 2 * np.pi * (data[:, 0] - data[0, 0]) / (period * dt)
    q = np.radians(data[:, 1].reshape(-1, period))
    i = data[:, 2].reshape(-1, period)
    # Fit both quadratures and DC using the observed sample times.
    z = []
    qmag = []
    for angle, current, p in zip(q, i, phase.reshape(-1, period)):
        design = np.column_stack([np.ones(period), np.cos(p), np.sin(p)])
        h = np.linalg.lstsq(design, np.column_stack([angle, current]), rcond=None)[0]
        q1, i1 = h[1] - 1j * h[2]
        if abs(q1) < 0.85 * np.radians(amplitude) or abs(q1) > 1.15 * np.radians(
            amplitude
        ):
            raise ValueError("encoder excursion differs from the declared excitation")
        z.append(i1 / q1)
        qmag.append(abs(q1))
    z = np.array(z)
    ratio = z.mean()
    omega = 2 * np.pi / (dt * 1e-9 * period)
    quant_q = np.radians(cal["encoder_lsb_deg"]) * 1.02
    quant_i = cal["current_lsb_a"] * 1.02
    if min(qmag) <= quant_q:
        raise ValueError("encoder resolution cannot separate the excitation")
    quant = (quant_i + max(abs(z)) * quant_q) / (min(qmag) - quant_q)
    theta = omega * cal["residual_clock_skew_ms"] * 0.001
    if theta >= np.pi / 2:
        raise ValueError("clock uncertainty cannot resolve the current quadratures")
    bound = (
        max(abs(z.real - ratio.real))
        + quant
        + max(abs(z.imag)) * np.sin(theta)
        + max(abs(z.real)) * (1 - np.cos(theta))
        + abs(ratio.real) * cal["relative_gain_drift"]
    )
    return dict(
        x=-(omega**2),
        y=float(ratio.real),
        error=float(bound),
        quadrature=float(ratio.imag),
    )


def slope(points, hold):
    train = [p for k, p in points.items() if k != hold]
    x, y, e = np.array([[p[k] for p in train] for k in ("x", "y", "error")])
    coeff = (x - x.mean()) / sum((x - x.mean()) ** 2)
    s = coeff @ y
    radius = abs(coeff) @ e
    for k, p in points.items():
        weights = 1 / len(x) + (p["x"] - x.mean()) * coeff
        if abs(p["y"] - weights @ y) > p["error"] + abs(weights) @ e:
            raise ValueError(f"frequency response inconsistent at period {k}")
    return float(s), float(radius)


def estimate(path, cal):
    stations = cal["station_radii_mm"]
    amplitudes = cal["amplitudes_deg"]
    periods = cal["period_samples"]
    hold = cal["withheld_period_samples"]
    if (
        len(stations) != 3
        or sorted(set(stations)) != stations
        or min(stations) <= 0
        or len(set(periods)) < 4
        or len(periods) != len(set(periods))
        or min(periods) < 16
        or hold not in periods
        or len(set(amplitudes)) < 2
        or min(amplitudes) <= 0
    ):
        raise ValueError(
            "need three distinct radii, two amplitudes and three training periods plus a withheld period"
        )
    positive = (
        "sample_interval_ns",
        "pair_mass_kg",
        "near_tare_kgm2",
        "encoder_lsb_deg",
        "current_lsb_a",
    )
    bounds = (
        "residual_clock_skew_ms",
        "relative_gain_drift",
        "radius_tolerance_mm",
        "pair_mass_tolerance_kg",
        "near_tare_tolerance_kgm2",
    )
    if any(not np.isfinite(cal[k]) or cal[k] <= 0 for k in positive) or any(
        not np.isfinite(cal[k]) or cal[k] < 0 for k in bounds
    ):
        raise ValueError("invalid calibration inputs")
    rad = np.array(stations) / 1000
    dr = cal["radius_tolerance_mm"] / 1000
    m, dm = cal["pair_mass_kg"], cal["pair_mass_tolerance_kg"]
    tare, dtare = cal["near_tare_kgm2"], cal["near_tare_tolerance_kgm2"]
    if dr >= min(rad) or min(np.diff(rad)) <= 2 * dr or dm >= m or dtare >= tare:
        raise ValueError("reference uncertainties cannot distinguish stations or tare")
    groups = records(path)
    if groups.keys() != set(product(stations, amplitudes, periods)):
        raise ValueError("incomplete station, amplitude or frequency matrix")
    near, mid, far = stations
    delta = m * (rad[2] ** 2 - rad[0] ** 2)
    dmin = (m - dm) * ((rad[2] - dr) ** 2 - (rad[0] + dr) ** 2)
    dmax = (m + dm) * ((rad[2] + dr) ** 2 - (rad[0] - dr) ** 2)
    weights = [
        (b * b - a * a) / (c * c - a * a)
        for a, b, c in product(*[(v - dr, v + dr) for v in rad])
    ]
    fits = []
    for amp in amplitudes:
        response = {
            r: {k: harmonic(groups[r, amp, k], k, amp, cal) for k in periods}
            for r in stations
        }
        s = {r: slope(response[r], hold) for r in stations}
        sn, en = s[near]
        sf, ef = s[far]
        sm, em = s[mid]
        if sn <= en or (sf - ef) - (sn + en) <= 0:
            raise ValueError("added reference inertia is unresolved")
        # The middle station does not contribute to either fitted parameter.
        mid_predictions = [
            (1 - w) * (sn + nerr) + w * (sf + ferr)
            for w, nerr, ferr in product(weights, (-en, en), (-ef, ef))
        ]
        if sm + em < min(mid_predictions) or sm - em > max(mid_predictions):
            raise ValueError("withheld intermediate inertia is inconsistent")
        gain = delta / (sf - sn)
        rotor = gain * sn - tare
        lo = dmin * (sn - en) / (sf + ef - sn + en) - (tare + dtare)
        hi = dmax * (sn + en) / (sf - ef - sn - en) - (tare - dtare)
        fits.append(
            dict(
                amplitude_deg=amp,
                torque_per_amp_nm=gain,
                rotor_kgm2=rotor,
                interval_kgm2=[lo, hi],
                station_slopes=s,
                withheld_midpoint_prediction=[
                    min(mid_predictions),
                    max(mid_predictions),
                ],
                response=response,
            )
        )
    intervals = [f["interval_kgm2"] for f in fits]
    if max(a for a, _ in intervals) > min(b for _, b in intervals):
        raise ValueError("amplitudes give inconsistent effective inertia")
    low = min(a for a, b in intervals)
    high = max(b for a, b in intervals)
    optical = (0.9 * REFLECTED_KGM2, 1.1 * REFLECTED_KGM2)
    decision = (
        "in-range"
        if low >= optical[0] and high <= optical[1]
        else "out-of-range"
        if high < optical[0] or low > optical[1]
        else "indeterminate"
    )
    return dict(
        decision=decision,
        rotor_kgm2=np.mean([f["rotor_kgm2"] for f in fits]),
        interval_kgm2=[low, high],
        optical_range_kgm2=optical,
        added_difference_kgm2=delta,
        fits=fits,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("calibration", type=Path)
    parser.add_argument("samples", type=Path)
    parser.add_argument("--force-calibration", type=Path)
    parser.add_argument("--force-samples", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        cal = json.loads(args.calibration.read_text())
        fit = estimate(args.samples, cal)
        if bool(args.force_calibration) != bool(args.force_samples):
            raise ValueError("provide the force calibration and samples together")
        if args.force_samples:
            from inertia_gain import witness

            direct = witness(
                args.force_samples,
                cal,
                json.loads(args.force_calibration.read_text()),
                fit,
            )
            result = dict(
                decision=direct["decision"], added_inertia=fit, force_witness=direct
            )
        else:
            result = dict(
                decision="unconfirmed",
                added_inertia=fit,
                reason="an independent effective torque check is required for installation",
            )
    except (ValueError, KeyError) as exc:
        result = dict(decision="invalid", reason=str(exc))
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    raise SystemExit(0 if result["decision"] == "in-range" else 1)
