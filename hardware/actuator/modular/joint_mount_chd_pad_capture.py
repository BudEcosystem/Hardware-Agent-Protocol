"""Check synchronized four-pad force measurements through a bench stop."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

# Fits the 900 x 700 mm commissioning footprint. +Z means compression.
PADS = [(-0.45, -0.35), (-0.45, 0.35), (0.45, -0.35), (0.45, 0.35)]
COLUMNS = ["time_ms", "pad_x_m", "pad_y_m", "fx_n", "fy_n", "normal_n"]


def analyze(path, meta):
    mu = float(meta["design_friction"])
    error = np.asarray(meta["absolute_channel_error_n"], dtype=float)
    window = np.array(
        [
            meta["trigger_ms"],
            meta["observed_standstill_ms"],
            meta["required_pretrigger_ms"],
            meta["required_poststop_ms"],
            meta["max_sample_gap_ms"],
        ],
        dtype=float,
    )
    if (
        error.shape != (3,)
        or not np.all(np.isfinite(error))
        or np.any(error < 0)
        or not np.isfinite(mu)
        or mu <= 0
    ):
        raise ValueError(
            "supply a finite positive friction coefficient and three nonnegative channel errors"
        )
    trigger, stopped, pre, post, max_gap = window
    if (
        not np.isfinite(window).all()
        or stopped <= trigger
        or min(pre, post, max_gap) <= 0
    ):
        raise ValueError("invalid independent trigger, standstill or coverage window")
    times = []
    forces = []
    batch = {}
    with Path(path).open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != COLUMNS:
            raise ValueError("force channel header differs from the four-pad template")
        for row in reader:
            t, x, y, fx, fy, n = (float(row[k]) for k in COLUMNS)
            if not np.isfinite([t, x, y, fx, fy, n]).all():
                raise ValueError("nonfinite pad measurement")
            if not times or t != times[-1]:
                if times:
                    if set(batch) != set(PADS):
                        raise ValueError("incomplete simultaneous pad sample")
                    forces.append([batch[pt] for pt in PADS])
                    if t <= times[-1] or t - times[-1] > max_gap + 1e-7:
                        raise ValueError("unordered or missing sample time")
                times.append(t)
                batch = {}
            if (x, y) not in PADS or (x, y) in batch:
                raise ValueError("incorrect or repeated pad coordinates")
            batch[(x, y)] = [fx, fy, n]
    if set(batch) != set(PADS):
        raise ValueError("incomplete simultaneous pad sample")
    forces.append([batch[pt] for pt in PADS])
    if times[0] > trigger - pre + 1e-7 or times[-1] < stopped + post - 1e-7:
        raise ValueError(
            "capture does not cover the full stop plus pretrigger and hold"
        )
    f = np.asarray(forces)
    normal_lo = f[:, :, 2] - error[2]
    normal_hi = f[:, :, 2] + error[2]
    tangent = np.abs(f[:, :, :2])
    shear_hi = np.linalg.norm(tangent + error[:2], axis=2)
    shear_lo = np.linalg.norm(np.maximum(0, tangent - error[:2]), axis=2)
    guaranteed = mu * normal_lo - shear_hi
    favorable = mu * normal_hi - shear_lo
    outside = (favorable < 0) | (normal_hi <= 0)
    proven = (guaranteed > 0) & (normal_lo > 0)
    # Strict positive reserve is needed for an inside result. Any ambiguous
    # sign inside the uncertainty interval requires better measurement.
    status = (
        "outside" if outside.any() else ("inside" if proven.all() else "indeterminate")
    )
    i, j = np.unravel_index(guaranteed.argmin(), guaranteed.shape)
    return dict(
        status=status,
        samples_per_pad=len(times),
        pad_count=len(PADS),
        duration_ms=times[-1] - times[0],
        maximum_sample_gap_ms=float(np.max(np.diff(times))),
        samples_with_confirmed_exceedance=int(outside.any(1).sum()),
        samples_with_unresolved_margin=int((~proven & ~outside).any(1).sum()),
        worst_lower_margin=dict(
            time_ms=times[i],
            pad_xy_m=PADS[j],
            measured_force_n=f[i, j].tolist(),
            lower_compression_n=normal_lo[i, j],
            upper_shear_n=shear_hi[i, j],
            friction_reserve_lower_n=guaranteed[i, j],
            friction_reserve_upper_n=favorable[i, j],
        ),
    )


def examples():
    from joint_mount_chd_clamp_motion import DEST, DT, read, acceptance
    from joint_mount_chd_clamp_floor import ROOT
    from joint_mount_chd_floor_support import floor_maps, shifted

    study = read(DEST / "stop-witness.json")
    w = study["single_30n_force_zero_free_couple"]
    root = read(DEST / "guide-zones.json")["refusal_sample"]["archive_tick"]
    rec = read(DEST / "records.json")["segments"]
    stop = next(r for r in rec if r["offset"] <= root < r["offset"] + r["samples"])
    assert stop["mode"] == "stop-80"
    ref = next(
        r
        for r in rec
        if r["mode"] == "inspection"
        and r["operation_id"] == stop["operation_id"]
        and r["segment"] == stop["segment"]
    )
    idx = ref["offset"] + stop["trigger_tick"]
    beg = stop["offset"]
    end = beg + stop["samples"]
    ids = np.r_[np.arange(idx - 10, idx), np.arange(beg, end), np.full(11, end - 1)]
    times = (np.arange(len(ids)) - 10) * 1000 * DT
    with np.load(DEST / "traces.npz") as trace:
        load = shifted(trace["body"][ids], ROOT)
        flange = ROOT + trace["flange"][ids]
        axis = trace["axis"][ids]
    depth = float(
        np.dot(
            w["position_from_floor_m"] - flange[10 + root - beg], axis[10 + root - beg]
        )
    )
    assert min(abs(depth - v) for v in (0.025, 0.050)) < 1e-8
    force = np.asarray(w["external_force_n"])
    load[:, :3] += force
    load[:, 3:] += np.cross(flange + depth * axis, force)
    feet, maps = floor_maps((0.45, 0.35))
    demands = np.einsum("pij,tj->tpi", maps, load)
    # Static-frame reaction directions on the bench. The stationary scale
    # examples use the same total and CG with the low pair 2 N below reading.
    demands[:, :, :2] *= -1
    folder = DEST / "capture"
    folder.mkdir(exist_ok=True)
    meta = dict(
        source="Synthetic forces required for the no-slip stop model",
        design_friction=0.2,
        absolute_channel_error_n=[0.05, 0.05, 0.05],
        trigger_ms=0.0,
        observed_standstill_ms=(stop["samples"] - 1) * DT * 1000,
        required_pretrigger_ms=20.0,
        required_poststop_ms=20.0,
        max_sample_gap_ms=2.0,
        force_n=force.tolist(),
        work_point_mm=depth * 1000,
    )
    acceptance.save(folder / "example-settings.json", meta)
    for name, diag in (("diagonal", 35), ("releveled", 20)):
        f = demands.copy()
        f[:, :, 2] += 60 * 9.81 / 4 + diag * np.sign(feet[:, 0] * feet[:, 1])
        path = folder / (name + ".csv")
        with path.open("w", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(COLUMNS)
            for ts, vals in zip(times, f):
                for (x, y), v in zip(PADS, vals):
                    writer.writerow([round(ts, 8), x, y, *v])
        result = analyze(path, meta)
        assert result["status"] == {"diagonal": "outside", "releveled": "inside"}[name]
        acceptance.save(folder / (name + "-analysis.json"), result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("examples")
    p = sub.add_parser("assess")
    p.add_argument("csv", type=Path)
    p.add_argument("settings", type=Path)
    args = parser.parse_args()
    if args.action == "examples":
        examples()
    else:
        print(
            json.dumps(
                analyze(args.csv, json.loads(args.settings.read_bytes())), indent=2
            )
        )
