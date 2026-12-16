"""Independent signed-load conversion witness using an instrumented tangential line."""

import csv
import gzip
import hashlib
import io
import json
import math
from collections import defaultdict

import numpy as np

from inertia_fit import COLUMNS, OUT, estimate

FORCE_COLUMNS = ("station_mm", "side", "time_ns", "angle_deg", "current_a", "tension_n")


def moment_arm(q, eye, anchor):
    xy = np.stack(
        [
            eye[0] * np.cos(q) - eye[1] * np.sin(q),
            eye[1] * np.cos(q) + eye[0] * np.sin(q),
        ],
        axis=-1,
    )
    line = anchor - xy
    length = np.linalg.norm(line, axis=-1)
    direction = line / np.expand_dims(length, -1)
    return xy[..., 0] * direction[..., 1] - xy[..., 1] * direction[..., 0]


def witness(path, cal, ref, fit):
    if (
        any(
            not np.isfinite(ref[k]) or ref[k] <= 0
            for k in (
                "force_bound_n",
                "moment_arm_bound_mm",
                "differential_parasitic_bound_nm",
                "amplitude_deg",
            )
        )
        or type(ref["period_samples"]) is not int
        or ref["period_samples"] < 16
    ):
        raise ValueError("invalid force reference calibration")
    groups = defaultdict(list)
    with gzip.open(path, "rt") as stream:
        d = csv.DictReader(stream)
        if tuple(d.fieldnames or ()) != FORCE_COLUMNS:
            raise ValueError("unrecognized force witness fields")
        for r in d:
            groups[int(r["station_mm"]), int(r["side"])].append(
                [float(r[k]) for k in FORCE_COLUMNS[2:]]
            )
    stations = cal["station_radii_mm"]
    if groups.keys() != set((r, s) for r in stations for s in (-1, 1)):
        raise ValueError("incomplete opposite-load pairs")
    estimates = {}
    for r in stations:
        means = []
        profiles = []
        eye = np.array(ref["eye_mm"][str(r)]) * 0.001
        if eye.shape != (2,) or not np.isfinite(eye).all() or np.linalg.norm(eye) <= 0:
            raise ValueError("invalid force attachment coordinates")
        for side in (-1, 1):
            anchor = (
                np.asarray(ref["anchor_mm"][str(r)][str(side)], dtype=float) * 0.001
            )
            if (
                anchor.shape != (2,)
                or not np.isfinite(anchor).all()
                or np.linalg.norm(anchor - eye) <= 0.05
            ):
                raise ValueError("invalid surveyed force anchor")
            data = np.array(groups[r, side])
            n = ref["period_samples"]
            if (
                len(data) < 4 * n
                or len(data) % n
                or not np.isfinite(data).all()
                or np.max(
                    abs(
                        data[:, 0]
                        - data[0, 0]
                        - np.arange(len(data)) * cal["sample_interval_ns"]
                    )
                )
                > cal["sample_interval_ns"] * 0.01
            ):
                raise ValueError("irregular or incomplete force witness")
            _, q, i, tension = data.T
            if tension.min() <= 0:
                raise ValueError("force reference lost tension")
            q = q.reshape(-1, n)
            if (
                np.max(np.abs(np.ptp(q, axis=1) / 2 - ref["amplitude_deg"])) > 0.1
                or np.ptp(q[:, 0]) > 0.02
            ):
                raise ValueError("force witness did not reproduce closed motion cycles")
            profile = q.mean(axis=0)
            profiles.append(profile - profile.mean())
            arm = moment_arm(
                np.radians(q),
                eye,
                np.array(ref["anchor_mm"][str(r)][str(side)]) * 0.001,
            )
            tau = (tension.reshape(-1, n) * arm).mean(axis=1)
            amps = i.reshape(-1, n).mean(axis=1)
            # Includes calibration limits for the measured force, line direction and polarity-dependent friction.
            tau_err = (
                np.ptp(tau)
                + np.linalg.norm(eye) * ref["force_bound_n"]
                + max(tension) * ref["moment_arm_bound_mm"] * 0.001
            )
            amp_err = (
                np.ptp(amps)
                + cal["current_lsb_a"]
                + abs(amps.mean()) * cal["relative_gain_drift"]
            )
            means.append((tau.mean(), tau_err, amps.mean(), amp_err, q.mean()))
        if np.max(abs(profiles[0] - profiles[1])) > 0.03:
            raise ValueError("opposite loads have different angle trajectories")
        neg, pos = means
        if abs(pos[4] - neg[4]) > 0.15:
            raise ValueError("opposite loads differ in mean output angle")
        torque = pos[0] - neg[0]
        amp = neg[2] - pos[2]
        et = pos[1] + neg[1] + ref["differential_parasitic_bound_nm"]
        ei = neg[3] + pos[3]
        if torque <= et or amp <= ei:
            raise ValueError("opposite loads cannot resolve current conversion")
        estimates[r] = dict(
            gain_nm_per_a=torque / amp,
            interval=[(torque - et) / (amp + ei), (torque + et) / (amp - ei)],
        )
    if fit["decision"] == "invalid":
        return dict(decision="invalid", reason=fit["reason"], stations=estimates)
    near = stations[0]
    m = cal["pair_mass_kg"]
    dm = cal["pair_mass_tolerance_kg"]
    dr = cal["radius_tolerance_mm"] * 0.001
    j0 = cal["near_tare_kgm2"]
    dj = cal["near_tare_tolerance_kgm2"]
    limits = []
    for r in stations:
        gainlo, gainhi = estimates[r]["interval"]
        a = near * 0.001
        b = r * 0.001
        min_tare = j0 - dj + (m - dm) * max(0.0, (b - dr) ** 2 - (a + dr) ** 2)
        max_tare = (
            j0 + dj + (m + dm) * ((b + dr) ** 2 - (a - dr) ** 2)
            if r != near
            else j0 + dj
        )
        for f in fit["fits"]:
            slope, err = (
                f["station_slopes"][str(r)]
                if str(r) in f["station_slopes"]
                else f["station_slopes"][r]
            )
            lo = (slope - err) * gainlo - max_tare
            hi = (slope + err) * gainhi - min_tare
            limits.append([lo, hi])
    joint_interval = fit["interval_kgm2"]
    if max([joint_interval[0]] + [a for a, b in limits]) > min(
        [joint_interval[1]] + [b for a, b in limits]
    ):
        return dict(
            decision="invalid",
            reason="external torque and added-inertia estimates disagree",
            stations=estimates,
            external_kgm2=limits,
        )
    all_lo = min([joint_interval[0]] + [a for a, b in limits])
    all_hi = max([joint_interval[1]] + [b for a, b in limits])
    lo, hi = fit["optical_range_kgm2"]
    decision = (
        "in-range"
        if lo <= all_lo <= all_hi <= hi
        else "out-of-range"
        if all_hi < lo or all_lo > hi
        else "indeterminate"
    )
    return dict(
        decision=decision,
        stations=estimates,
        external_union_kgm2=[min(a for a, b in limits), max(b for a, b in limits)],
    )


def distorted_control(bench, cal, geo):
    src = next(r for r in bench if r["serial"] == "CONTROL-high")
    ratios = {
        r: (1.09 + g["added_inertia_kgm2"])
        / (src["planted_kgm2"] + g["added_inertia_kgm2"])
        for r, g in geo.items()
    }
    scale = {int(r): v / ratios["90"] for r, v in ratios.items()}
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    with gzip.open(OUT / src["file"], "rt") as stream:
        for row in csv.DictReader(stream):
            row["current_a"] = (
                f"{float(row['current_a']) * scale[int(row['station_mm'])]:.8f}"
            )
            w.writerow(row)
    path = OUT / "samples/CONTROL-load-gain.csv.gz"
    path.write_bytes(gzip.compress(out.getvalue().encode(), mtime=0))
    return {
        **src,
        "serial": "CONTROL-load-gain",
        "file": str(path.relative_to(OUT)),
        "fault": "load-gain",
        "result": estimate(path, cal),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }, scale


def force_samples(row, cal, ref, geo, rng, scale):
    name = row["serial"]
    # Follow the amplifier calibration shared by both independent synthetic instruments.
    k = row["planted_gain_nm_per_a"]
    j = row["planted_kgm2"]
    t = io.StringIO()
    w = csv.writer(t, lineterminator="\n")
    w.writerow(FORCE_COLUMNS)
    dt = 0.001
    n = ref["period_samples"]
    A = np.radians(ref["amplitude_deg"])
    omega = 2 * np.pi / (n * 0.005)
    for r in cal["station_radii_mm"]:
        eye = np.array(ref["eye_mm"][str(r)]) * 0.001
        K = k
        for side in (-1, 1):
            anchor = np.array(ref["anchor_mm"][str(r)][str(side)]) * 0.001
            q = 0.0
            v = omega * A
            current = 0.0
            integral = 0.0
            for step in range(14 * n * 5):
                now = dt * step
                xy = (
                    eye[0] * math.cos(q) - eye[1] * math.sin(q),
                    eye[1] * math.cos(q) + eye[0] * math.sin(q),
                )
                dx, dy = anchor[0] - xy[0], anchor[1] - xy[1]
                span = math.hypot(dx, dy)
                tension = 6.0 + 70 * (span - 0.45)
                tau = tension * (xy[0] * dy - xy[1] * dx) / span
                if step >= 9 * n * 5 and step % 5 == 0:
                    reading = np.degrees(q) + rng.normal(0, 0.00017)
                    amp = current * scale[r] + 0.002 + rng.normal(0, 0.00008)
                    w.writerow(
                        (
                            r,
                            side,
                            step * 1000000,
                            f"{reading:.6f}",
                            f"{amp:.6f}",
                            f"{tension + rng.normal(0, 0.003):.5f}",
                        )
                    )
                target = A * math.sin(omega * now)
                speed = A * omega * math.cos(omega * now)
                integral += dt * (target - q)
                inertia = j + geo[str(r)]["added_inertia_kgm2"]
                u = (
                    -(1.09 + geo[str(r)]["added_inertia_kgm2"]) * omega**2 * target
                    + 640 * (target - q)
                    + 55 * (speed - v)
                    + 120 * integral
                    + 0.61 * math.tanh(speed / 0.008)
                    - side * 6 * eye[0]
                ) / 42
                nxt = current + (u - current) * (1 - math.exp(-dt / 0.0024))
                acc = (
                    K * (current + nxt) / 2
                    + tau
                    - 0.70 * math.tanh(v / 0.009)
                    - 0.65 * v
                    - 0.7 * q
                    - 0.023 * math.sin(8 * q + 0.35)
                ) / inertia
                q += dt * v + 0.5 * dt * dt * acc
                v += dt * acc
                current = nxt
    path = OUT / "samples" / (name + "-force.csv.gz")
    path.write_bytes(gzip.compress(t.getvalue().encode(), mtime=0))
    return path


def main():
    cal = json.loads((OUT / "calibration.json").read_text())
    rows = json.loads((OUT / "benchmark.json").read_text())["specimens"]
    geo = json.loads((OUT / "geometry.json").read_text())["stations"]
    ref = dict(
        eye_mm={},
        anchor_mm={},
        period_samples=250,
        amplitude_deg=1.4,
        force_bound_n=0.015,
        moment_arm_bound_mm=0.5,
        differential_parasitic_bound_nm=0.018,
    )
    for r in cal["station_radii_mm"]:
        x = 205 if r == 305 else 305
        ref["eye_mm"][str(r)] = [x, 23]
        ref["anchor_mm"][str(r)] = {str(side): [x, 23 + 450 * side] for side in (-1, 1)}
    (OUT / "force-calibration.json").write_text(json.dumps(ref, indent=2) + "\n")
    extra, scales = distorted_control(rows, cal, geo)
    rows.append(extra)
    results = []
    for index, row in enumerate(rows):
        # Reconstruct instrument gain as generated by inertia_benchmark, independently of its fit.
        gain = row["planted_current_scale"]
        gains = {
            r: gain
            * (
                scales[r]
                if row["fault"] == "load-gain"
                else 1.18
                if row["fault"] == "mid-gain" and r == 205
                else 1.0
            )
            for r in cal["station_radii_mm"]
        }
        path = force_samples(
            row, cal, ref, geo, np.random.default_rng(4100 + index), gains
        )
        r = witness(path, cal, ref, row["result"])
        results.append(
            dict(
                serial=row["serial"],
                source=row["file"],
                source_sha256=row["sha256"],
                force_samples=str(path.relative_to(OUT)),
                force_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                added_inertia_decision=row["result"]["decision"],
                **r,
            )
        )
        print(
            row["serial"],
            row["result"]["decision"],
            r["decision"],
            r.get("reason", ""),
            flush=True,
        )
    (OUT / "force-witness.json").write_text(
        json.dumps(
            dict(station_gain_fault_factors=scales, specimens=results),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
