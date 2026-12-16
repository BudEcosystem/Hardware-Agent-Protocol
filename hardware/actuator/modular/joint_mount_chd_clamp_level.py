"""Find a four-pad preload adjustment that preserves bench mass and center of gravity."""

import argparse
import asyncio
import csv
import math
from pathlib import Path

import numpy as np
from joint_mount_chd_clamp_pad_trial import FEET, DEST, acquire, acceptance, survey
from joint_mount_chd_clamp_motion import read


def diagonal_adjustment(lower, demands, reserve_n, step_n):
    lower, demands = (np.asarray(v, dtype=float) for v in (lower, demands))
    if (
        lower.shape != (4,)
        or demands.shape != (4,)
        or not np.isfinite([lower, demands]).all()
        or min(lower) <= 0
    ):
        raise ValueError("invalid pad bounds")
    if not np.isfinite([reserve_n, step_n]).all() or reserve_n < 0 or step_n <= 0:
        raise ValueError("invalid reserve or preload increment")
    signs = np.sign(FEET[:, 0] * FEET[:, 1])
    # Equal and opposite diagonal changes are the only normal-force
    # redistribution at these four coplanar pads with fixed weight and CG.
    need = demands + reserve_n - lower
    lo = math.ceil(max(need[signs > 0]) / step_n)
    hi = math.floor(-max(need[signs < 0]) / step_n)
    if lo > hi:
        raise ValueError("no diagonal redistribution meets every pad bound")
    steps = min(hi, max(lo, 0))
    delta = steps * step_n * signs
    np.testing.assert_allclose(np.r_[delta.sum(), delta @ FEET], [0, 0, 0], atol=1e-9)
    return delta


def assess(path, reserve, step):
    floors = read(DEST / "floor-study.json")
    demands = np.asarray(floors["combined_per_foot_demand_n"])
    lower = survey(path)
    change = diagonal_adjustment(lower, demands, reserve, step)
    return dict(
        survey_sha256=acceptance.digest(path),
        floor_sha256=acceptance.digest(DEST / "floor-study.json"),
        pad_xy_m=FEET.tolist(),
        combined_demand_n=demands.tolist(),
        scale_lower_n=lower.tolist(),
        reserve_target_n=reserve,
        adjustment_quantum_n=step,
        adjust_reading_by_n=change.tolist(),
        resulting_reserve_n=(lower + change - demands).tolist(),
    )


def prepare():
    source = DEST / "diagonal/survey.csv"
    folder = DEST / "releveled"
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "installation.json").exists():
        raise FileExistsError("work order already acquired")
    result = assess(source, 5, 1)
    delta = dict(zip(map(tuple, FEET), result["adjust_reading_by_n"], strict=True))
    with source.open() as f, (folder / "survey.csv").open("w", newline="") as out:
        reader = csv.DictReader(f)
        writer = csv.DictWriter(out, fieldnames=reader.fieldnames)
        writer.writeheader()
        for r in reader:
            xy = tuple(float(r[k]) for k in ("x_m", "y_m"))
            r["measured_bench_only_n"] = float(r["measured_bench_only_n"]) + delta[xy]
            writer.writerow(r)
    result["releveled_survey_sha256"] = acceptance.digest(folder / "survey.csv")
    acceptance.save(folder / "adjustment.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="action", required=True)
    subs.add_parser("prepare")
    subs.add_parser("live")
    s = subs.add_parser("assess")
    s.add_argument("survey", type=Path)
    s.add_argument("--reserve", type=float, default=5)
    s.add_argument("--step", type=float, default=1)
    args = p.parse_args()
    if args.action == "assess":
        import json

        print(json.dumps(assess(args.survey, args.reserve, args.step), indent=2))
    elif args.action == "prepare":
        prepare()
    else:
        asyncio.run(acquire("releveled"))
