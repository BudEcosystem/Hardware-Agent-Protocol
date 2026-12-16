"""Forward simulation of a current-controlled spindle for blind added-inertia measurements."""

import csv
import gzip
import hashlib
import io
import json
import math
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from inertia_fit import COLUMNS, OUT, estimate
from kit import REFLECTED_KGM2


def calibration(wide=True):
    g = json.loads((OUT / "geometry.json").read_text())
    near = g["stations"]["90"]
    return dict(
        fixture=g["assembly"],
        source="synthetic commissioning benchmark",
        station_radii_mm=g["station_radius_mm"],
        near_tare_kgm2=near["added_inertia_kgm2"],
        pair_mass_kg=near["weighed_pair_kg"],
        near_tare_tolerance_kgm2=0.0025,
        pair_mass_tolerance_kg=0.003,
        radius_tolerance_mm=0.08,
        sample_interval_ns=5_000_000,
        encoder_lsb_deg=0.000125,
        current_lsb_a=0.00005,
        relative_gain_drift=0.0005,
        residual_clock_skew_ms=0.12,
        amplitudes_deg=[1.0, 1.4] if wide else [1.2, 2.0],
        period_samples=[500, 250, 120, 180] if wide else [400, 250, 180, 320],
        withheld_period_samples=180 if wide else 320,
    )


def generate(job):
    name, inertia, seed, fault, wide, repeat = job
    cal = calibration(wide)
    rng = np.random.default_rng(seed)
    geometry = json.loads((OUT / "geometry.json").read_text())["stations"]
    K = rng.uniform(37, 44)
    pair_mass = cal["pair_mass_kg"] + rng.uniform(-0.002, 0.002)
    tare = cal["near_tare_kgm2"] + rng.uniform(-0.0015, 0.0015)
    radii = {r: (r + rng.uniform(-0.05, 0.05)) * 0.001 for r in cal["station_radii_mm"]}
    encoder_gain = 1 + rng.uniform(-0.0004, 0.0004)
    current_gain = 1 + rng.uniform(-0.015, 0.015)
    measured = io.StringIO()
    writer = csv.writer(measured, lineterminator="\n")
    writer.writerow(COLUMNS)
    previous = 0
    for station in cal["station_radii_mm"]:
        added = tare + pair_mass * (radii[station] ** 2 - radii[90] ** 2)
        gain = current_gain * (1 + rng.uniform(-0.0003, 0.0003))
        if station == 205 and fault == "mid-gain":
            gain *= 1.18
        for amp in cal["amplitudes_deg"]:
            A = math.radians(amp)
            for n in cal["period_samples"]:
                T = n * 0.005
                omega = 2 * math.pi / T
                dt = 0.001
                sample_every = 5
                warm = 3 * n
                kept = 5 * n
                phase = rng.uniform(-math.pi, math.pi)
                t = np.arange((warm + kept) * sample_every) * dt
                target = A * np.sin(omega * t + phase)
                target_v = A * omega * np.cos(omega * t + phase)
                commanded_acc = -(omega**2) * target
                q = target[0]
                v = target_v[0]
                current = 0.0
                qlog = np.empty(len(t))
                ilog = np.empty(len(t))
                viscous = 0.65
                # Independent forward plant with bounded friction, elastic torque and drive lag.
                # The controller only knows the catalogue inertia and design fixture tare.
                kp, kd = (640, 55) if repeat else (210, 32)
                known = REFLECTED_KGM2 + geometry[str(station)]["added_inertia_kgm2"]
                for k in range(len(t)):
                    qlog[k] = q
                    ilog[k] = current
                    requested = (
                        known * commanded_acc[k]
                        + kp * (target[k] - q)
                        + kd * (target_v[k] - v)
                        + 0.61 * math.tanh(target_v[k] / 0.008)
                    ) / 42
                    new_current = current + (requested - current) * (
                        1 - math.exp(-dt / 0.0024)
                    )
                    drive = K * (new_current + current) / 2
                    resisting = (
                        0.70 * math.tanh(v / 0.009)
                        + viscous * v
                        + 0.7 * q
                        + 0.023 * math.sin(8 * q + 0.35)
                    )
                    a = (drive - resisting) / (inertia + added)
                    q += v * dt + 0.5 * dt * dt * a
                    v += a * dt
                    current = new_current
                idx = np.arange(warm, warm + kept) * sample_every
                lag = 0.07e-3 if fault != "clock" else 0.085
                current_at = np.interp(t[idx] - lag, t, ilog)
                count = cal["current_lsb_a"]
                angle = cal["encoder_lsb_deg"]
                obs_i = (
                    np.round(
                        (gain * current_at + 0.002 + rng.normal(0, 0.00008, len(idx)))
                        / count
                    )
                    * count
                )
                obs_q = (
                    np.round(
                        (
                            np.degrees(qlog[idx]) * encoder_gain
                            + 0.028
                            + rng.normal(0, 0.00017, len(idx))
                        )
                        / angle
                    )
                    * angle
                )
                for j, (qi, ia) in enumerate(zip(obs_q, obs_i)):
                    writer.writerow(
                        (
                            station,
                            amp,
                            n,
                            previous + j * cal["sample_interval_ns"],
                            f"{qi:.6f}",
                            f"{ia:.6f}",
                        )
                    )
                previous += (kept + warm) * cal["sample_interval_ns"]
    path = (
        OUT
        / "samples"
        / (name + ("-repeat" if repeat else "" if wide else "-narrow") + ".csv.gz")
    )
    path.write_bytes(gzip.compress(measured.getvalue().encode(), mtime=0))
    try:
        r = estimate(path, cal)
    except ValueError as exc:
        r = dict(decision="invalid", reason=str(exc))
    return dict(
        serial=name,
        file=str(path.relative_to(OUT)),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        planted_kgm2=inertia,
        planted_gain_nm_per_a=K,
        planted_current_scale=current_gain,
        fault=fault,
        tracking_gains=[kp, kd],
        result=r,
    )


def main():
    (OUT / "samples").mkdir(parents=True, exist_ok=True)
    cal = calibration()
    (OUT / "calibration.json").write_text(json.dumps(cal, indent=2) + "\n")
    jobs = [
        (f"SIM-J{i + 1}", v, 701 + i, None)
        for i, v in enumerate((1.07, 1.09, 1.11, 1.06, 1.10, 1.105))
    ]
    jobs.extend(
        (f"CONTROL-{name}", j, 900 + i, fault)
        for i, (name, j, fault) in enumerate(
            [
                ("low", 0.91, None),
                ("high", 1.28, None),
                ("edge", 1.192, None),
                ("gain", 1.09, "mid-gain"),
                ("clock", 1.09, "clock"),
            ]
        )
    )
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(generate, [(*j, True, False) for j in jobs]))
        narrow = list(pool.map(generate, [(*j, False, False) for j in jobs[:6]]))
        retry = [
            (i, j)
            for i, (j, row) in enumerate(zip(jobs, rows))
            if row["result"]["decision"] == "invalid"
        ]
        for (i, _), repeat in zip(
            retry, pool.map(generate, [(*j, True, True) for i, j in retry])
        ):
            repeat["first_acquisition"] = rows[i]
            rows[i] = repeat
    (OUT / "narrow-band.json").write_text(
        json.dumps(dict(calibration=calibration(False), specimens=narrow), indent=2)
        + "\n"
    )
    (OUT / "benchmark.json").write_text(
        json.dumps(dict(calibration=cal, specimens=rows), indent=2, allow_nan=False)
        + "\n"
    )
    for row in rows:
        r = row["result"]
        print(
            row["serial"],
            row["planted_kgm2"],
            r["decision"],
            r.get("interval_kgm2", r.get("reason")),
        )


if __name__ == "__main__":
    main()
