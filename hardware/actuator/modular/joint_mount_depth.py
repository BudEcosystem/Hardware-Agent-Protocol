"""Benchmark a pre-motor comparator sweep of all 16 upper post ends."""

import argparse
import hashlib
import json
import re
from uuid import uuid4
from pathlib import Path

import numpy as np
from scipy.optimize import linprog
from kit import Layout, POST_MOUNT
from assembly_scan.scan_motion.positioner import read
from assembly_scan.scan_motion.carriage_camera_release import save

# Conditional dimensional budgets in mm. Inverse gain is mm per indicated mm.
MASTER_ERROR = 0.005
READ_ERROR = 0.004
SEAT_ERROR = 0.015
LIMITS = (1.3, 1.7)
GAINS = (0.97, 1.03)
DRIFTS = (-0.08, 0.08)


def stations(layout):
    return [
        f"{i:02d}-joint-post-{j}"
        for i, (kind, _) in enumerate(layout.modules, 1)
        if kind == "joint"
        for j in range(1, 5)
    ]


def schedule(names):
    standards = [("master", z) for z in (0.8, 1.5, 7.0) for _ in range(3)]
    return [
        *standards,
        *[("post", n) for n in names],
        *[("post", n) for n in reversed(names)],
        *standards,
    ]


def sample(layout, fit, defect, seed):
    rng = np.random.default_rng(seed)
    names = stations(layout)
    rows = schedule(names)
    zero, gain, drift = (
        rng.uniform(-0.15, 0.15),
        rng.uniform(0.985, 1.015),
        rng.uniform(-0.055, 0.055),
    )
    refs = {z: z + rng.uniform(-MASTER_ERROR, MASTER_ERROR) for z in (0.8, 1.5, 7.0)}
    surfaces = {
        n: fit["nominal"]["depth_mm"] + rng.uniform(-0.035, 0.035) for n in names
    }
    if defect:
        surfaces[fit["instance"]] = fit["short"]["depth_mm"]
    readings = []
    for i, (kind, key) in enumerate(rows):
        t = i / (len(rows) - 1)
        height = (
            refs[key]
            if kind == "master"
            else surfaces[key] + rng.uniform(-SEAT_ERROR, SEAT_ERROR)
        )
        raw = (height - zero - drift * t) / gain + rng.uniform(-READ_ERROR, READ_ERROR)
        readings.append(
            dict(kind=kind, station=key, time=t, indicated_mm=round(raw, 6))
        )
    return dict(assembly=layout.identity, readings=readings), surfaces


def evaluate(layout, packet):
    rows = packet["readings"]
    names = stations(layout)
    required = schedule(names)
    if (
        packet["assembly"] != layout.identity
        or [(r["kind"], r["station"]) for r in rows] != required
    ):
        raise ValueError("incomplete or foreign depth sweep")
    if any(
        type(r[k]) not in (int, float) for r in rows for k in ("indicated_mm", "time")
    ):
        raise ValueError("comparator requires numeric time and indication")
    values = np.array([[1.0, r["indicated_mm"], r["time"]] for r in rows])
    if (
        not np.isfinite(values).all()
        or np.any(np.diff(values[:, 2]) <= 0)
        or values[0, 2] != 0
        or values[-1, 2] != 1
    ):
        raise ValueError("invalid comparator time or reading")
    cal = [
        i for i, r in enumerate(rows) if r["kind"] == "master" and r["station"] != 1.5
    ]
    X = values[cal]
    z = np.array([rows[i]["station"] for i in cal])
    allowance = MASTER_ERROR + GAINS[1] * (READ_ERROR + 0.0000005)
    A = np.concatenate((X, -X))
    b = np.r_[z + allowance, -z + allowance]

    def bound(v, extra):
        ends = []
        for sign in (1, -1):
            sol = linprog(
                v * sign,
                A_ub=A,
                b_ub=b,
                bounds=[(None, None), GAINS, DRIFTS],
                method="highs",
            )
            if not sol.success:
                raise ValueError(
                    "comparator masters disagree with calibration envelope"
                )
            ends.append(float(sign * (sol.fun - extra)))
        return ends

    holdouts = []
    by_station = {n: [] for n in names}
    for row, v in zip(rows, values, strict=True):
        if row["kind"] == "post":
            by_station[row["station"]].append(
                bound(v, GAINS[1] * (READ_ERROR + 0.0000005) + SEAT_ERROR)
            )
        elif row["station"] == 1.5:
            lo, hi = bound(v, allowance)
            if not lo <= 1.5 <= hi:
                raise ValueError(
                    "independent midpoint reference outside predicted interval"
                )
            holdouts.append([lo, hi])
    result = {}
    for n, pairs in by_station.items():
        lo = max(point[0] for point in pairs)
        hi = min(point[1] for point in pairs)
        if hi < lo:
            raise ValueError("independent probe placements disagree at " + n)
        result[n] = [lo, hi]
    failed = [n for n, (lo, hi) in result.items() if lo < LIMITS[0] or hi > LIMITS[1]]
    return dict(
        passed=not failed,
        failed=failed,
        limits_mm=LIMITS,
        post_intervals_mm=result,
        withheld_step_intervals_mm=holdouts,
    )


def incoming(layout, fit, *, short=False):
    build_id = uuid4().hex
    packet, _ = sample(layout, fit, short, uuid4().int % 2**32)
    return build_id, dict(**packet, build_id=build_id)


def enroll(layout, installation, measurement):
    build_id, packet = measurement
    if (
        layout.joint_mount != POST_MOUNT
        or not isinstance(build_id, str)
        or re.fullmatch("[0-9a-f]{32}", build_id) is None
    ):
        raise ValueError("incoming post inspection requires a registered build")
    doc = read(installation)
    path = installation.parent / "post-depth.json"
    save(path, packet)
    doc["post_depth"] = dict(
        profile="TA90-A/pre-motor-depth-1",
        build_id=build_id,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    save(installation, doc)


def verify(layout, installation, config):
    raw = (installation.parent / "post-depth.json").read_bytes()
    if (
        layout.joint_mount != POST_MOUNT
        or config["profile"] != "TA90-A/pre-motor-depth-1"
        or hashlib.sha256(raw).hexdigest() != config["sha256"]
    ):
        raise ValueError("incoming post depth evidence differs from enrollment")
    packet = json.loads(raw)
    if (
        not isinstance(config["build_id"], str)
        or re.fullmatch("[0-9a-f]{32}", config["build_id"]) is None
        or packet["build_id"] != config["build_id"]
    ):
        raise ValueError("incoming post depth belongs to a different build")
    result = evaluate(layout, packet)
    if not result["passed"]:
        raise ValueError(
            "incoming post depth outside inspection interval at "
            + ", ".join(result["failed"])
        )
    return dict(
        **config,
        post_intervals_mm=result["post_intervals_mm"],
        limits_mm=result["limits_mm"],
    )


def run(root):
    fit = read(root / "depth-check/fit.json")
    layout = Layout.read(root / "layout.json")
    for name, defect in (("nominal", False), ("short", True)):
        packet, truth = sample(layout, fit, defect, 720)
        estimate = evaluate(layout, packet)
        if not all(
            lo <= truth[n] <= hi
            for n, (lo, hi) in estimate["post_intervals_mm"].items()
        ):
            raise ValueError("reported depth interval excludes simulated surface")
        if estimate["failed"] != ([fit["instance"]] if defect else []):
            raise ValueError("wrong disposition")
        save(root / "depth-check" / (name + "-readings.json"), packet)
        save(root / "depth-check" / (name + "-evaluation.json"), estimate)


def boundary_study(root):
    fit = read(root / "depth-check/fit.json")
    layout = Layout.read(root / "layout.json")
    instance = fit["instance"]
    results = []
    # Reuse calibration and readout draws between different heights at each seed.
    seeds = list(range(1200, 1212))
    for z in (
        1.25,
        1.29,
        1.30,
        1.31,
        1.32,
        1.33,
        1.35,
        1.50,
        1.65,
        1.67,
        1.68,
        1.69,
        1.70,
        1.71,
        1.75,
    ):
        specimen = {**fit, "short": {**fit["short"], "depth_mm": z}}
        accepted = 0
        widths = []
        for seed in seeds:
            packet, truth = sample(layout, specimen, True, seed)
            report = evaluate(layout, packet)
            for n, (lo, hi) in report["post_intervals_mm"].items():
                if not lo <= truth[n] <= hi:
                    raise ValueError("estimated interval excluded a known surface")
            lo, hi = report["post_intervals_mm"][instance]
            widths.append(hi - lo)
            if report["passed"]:
                if not LIMITS[0] <= z <= LIMITS[1]:
                    raise ValueError("an out-of-window post was accepted")
                accepted += 1
        results.append(
            dict(
                depth_mm=z,
                admitted=accepted,
                held=len(seeds) - accepted,
                worst_interval_width_mm=max(widths),
            )
        )
    save(
        root / "depth-check/boundary-study.json",
        dict(
            builds=len(results) * len(seeds),
            stations_per_build=len(stations(layout)),
            seeds=seeds,
            station=instance,
            results=results,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--boundary-study", action="store_true")
    args = p.parse_args()
    if args.boundary_study:
        boundary_study(args.folder)
    else:
        run(args.folder)
