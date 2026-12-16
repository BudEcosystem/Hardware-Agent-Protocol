"""Compare candidate bearing tilt stiffness under a three-dimensional focus force."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json

import numpy as np

from joint_mount_chd_force_direction import (
    DIRECTORY,
    DEST,
    RUN,
    TRACE,
    digest,
    inputs,
    screen_insertion,
)


def directions():
    for elevation in (-90, -45, 0, 45, 90):
        step = 360 if abs(elevation) == 90 else (15 if elevation == 0 else 30)
        for azimuth in range(0, 360, step):
            e, a = np.deg2rad([elevation, azimuth])
            v = np.array([np.sin(e), np.cos(e) * np.cos(a), np.cos(e) * np.sin(a)])
            v[abs(v) < 1e-14] = 0
            yield f"{elevation}/{azimuth}", v


def blind_directions():
    # Disjoint, deterministic near-equal-area directions with no training poles.
    for i in range(64):
        axial = 1 - 2 * (i + 0.5) / 64
        theta = (i + 0.37) * np.pi * (3 - np.sqrt(5))
        radial = np.sqrt(1 - axial**2)
        yield str(i), np.array([axial, radial * np.cos(theta), radial * np.sin(theta)])


def sample(args, *, override=None):
    k, group, vectors, magnitudes = args
    rows = []
    for op, q, state, terms in inputs(k):
        if override is not None:
            terms = override
        for label, unit in vectors:
            for magnitude in magnitudes:
                force = (magnitude * unit).tolist()
                r = screen_insertion(
                    "focus", q, *state, guide_compliance=terms, local_force_n=force
                )
                rows.append(
                    dict(
                        bearing_nm_rad=k,
                        operation=op,
                        group=group,
                        direction=label,
                        magnitude_n=magnitude,
                        force_n=force,
                        **r,
                    )
                )
    return rows


def score(rows):
    offsets = [r["max_lateral_mm"] for r in rows if "max_lateral_mm" in r]
    reactions = [r["peak_guide_radial_n"] for r in rows if "peak_guide_radial_n" in r]
    passed = sum(
        bool(r.get("radial_and_tilt_pass") and r["peak_guide_radial_n"] <= 20)
        for r in rows
    )
    return dict(
        cases=len(rows),
        passed=passed,
        missed_inlet=sum(not r["capture_pass"] for r in rows),
        unresolved=sum("unresolved" in r for r in rows),
        max_lateral_mm=max(offsets, default=None),
        max_radial_n=max(reactions, default=None),
        min_inlet_mm=min(r["inlet_margin_mm"] for r in rows),
    )


def run(blind):
    path = DIRECTORY / "bearing-screen.json"
    if blind:
        previous = json.loads(path.read_text())
        k = previous["lowest_passing_sampled_bearing_nm_rad"]
        if k is None:
            raise ValueError("no tested bearing passed the directional screen")
        vectors = list(blind_directions())
        levels = (2.5, 5, 7.5, 10)
        jobs = [(k, "blind", vectors[i::6], levels) for i in range(6)]
    else:
        vectors = list(directions())
        jobs = [
            (k, "grid", vectors[i::2], (10,))
            for k in (60000, 100000, 125000, 150000)
            for i in range(2)
        ]
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = sum(pool.map(sample, jobs), [])
    by = {
        k: score([r for r in rows if r["bearing_nm_rad"] == k])
        for k in sorted({r["bearing_nm_rad"] for r in rows})
    }
    passing = [k for k, v in by.items() if v["passed"] == v["cases"]]
    data = dict(
        trace_sha256=digest(TRACE),
        episode_sha256=digest(RUN / "result.json"),
        guide_selection_sha256=digest(DEST / "orientation-sweep.json"),
        guide_force_ceiling_n=20,
        summary=by,
        lowest_passing_sampled_bearing_nm_rad=min(passing, default=None),
        cases=rows,
    )
    if blind:
        data["selection_sha256"] = digest(path)
        path = DIRECTORY / "independent-directions.json"
    path.write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps(by), flush=True)


def verify_remount():
    from functools import partial
    from joint_mount_chd_force_live import parameters

    source = DIRECTORY / "fit-uncertainty.json"
    k = min(
        int(k)
        for k, v in json.loads(source.read_text())["summary"].items()
        if v["passed"] == v["cases"]
    )
    terms, _, _ = parameters()
    jobs = []
    for group, vectors, levels in (
        ("grid", list(directions()), (10,)),
        ("independent", list(blind_directions()), (2.5, 5, 7.5, 10)),
    ):
        jobs.extend((k, group, vectors[i::6], levels) for i in range(6))
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = sum(pool.map(partial(sample, override=terms), jobs), [])
    stats = score(rows)
    (DIRECTORY / "remounted-directions.json").write_text(
        json.dumps(
            dict(
                tolerance_sha256=digest(source),
                bearing_nm_rad=k,
                compliance_yz_mm_n=terms,
                summary=stats,
                cases=rows,
            ),
            indent=2,
        )
        + "\n"
    )
    print(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--blind", action="store_true")
    group.add_argument("--verify-remount", action="store_true")
    a = p.parse_args()
    if a.verify_remount:
        verify_remount()
    else:
        run(a.blind)
