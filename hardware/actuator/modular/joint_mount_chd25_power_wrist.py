"""Route the distal power feed against the overhead fixture along all five missions."""

import argparse
import csv
import json
import itertools
from shutil import copyfile
import numpy as np

from joint_mount_chd25_power_spans import (
    DEST,
    LAYOUT,
    MISSION,
    MIN_RADIUS,
    OD,
    RADIUS,
    coefficients,
    curves,
    geometry,
    minimum_radius,
    solve,
    geometry_length,
)


def fixture_bounds():
    from joint_mount_chd_installed_fasteners import parts

    fixtures = parts(MISSION / "indexed-overhead-stations.step")
    transforms = json.loads((MISSION.parent / "guided-approach.json").read_bytes())[
        "world_from_station_cad_mm"
    ]
    result = {}
    for name, (s, _) in fixtures.items():
        box = s.BoundingBox()
        lo = np.array([box.xmin, box.ymin, box.zmin])
        hi = np.array([box.xmax, box.ymax, box.zmax])
        if name.endswith("-arbor"):
            t = np.array(transforms[name.removesuffix("-arbor")])
            axis = t[:3, 0]
            center = (t @ [0, 0, 236, 1])[:3]
            vertices = np.array(list(itertools.product(*zip(lo, hi)))) - center
            projections = vertices @ axis
            radius = np.linalg.norm(
                vertices - projections[:, None] * axis, axis=1
            ).max()
            caps = (
                center
                + np.array([projections.min(), projections.max()])[:, None] * axis
            )
            radial = radius * np.sqrt(np.maximum(0, 1 - axis**2))
            lo, hi = caps.min(0) - radial, caps.max(0) + radial
        result[name] = [lo.tolist(), hi.tolist()]
    assert len(result) == 52 and sum(n.endswith("-arbor") for n in result) == 4
    (DEST / "fixture-bounds.json").write_text(json.dumps(result, indent=2) + "\n")


def clearance(pts, error, bounds):
    # Each curve point lies within 'error' of a sampled point. The box of all
    # sampled points provides a quick bound before the pointwise distance.
    best = float("inf")
    worst = None
    low = pts.min(1)
    high = pts.max(1)
    for name, (lo, hi) in bounds.items():
        exterior = np.maximum(0, np.maximum(low - hi, lo - high))
        coarse = np.linalg.norm(exterior, axis=1) - error - OD / 2
        ids = np.flatnonzero(coarse < best)
        if len(ids) == 0:
            continue
        diff = np.maximum(0, np.maximum(pts[ids] - hi, lo - pts[ids]))
        distances = np.linalg.norm(diff, axis=-1).min(axis=1) - error[ids] - OD / 2
        at = distances.argmin()
        if distances[at] < best:
            best = float(distances[at])
            worst = (name, int(ids[at]))
    return best, worst


def run():
    archive = DEST / "adjusted"
    archive.mkdir(exist_ok=True)
    if not (archive / "segment-review.json").is_file():
        for n in (
            "span-schedule.csv",
            "length-study.json",
            "seated-cad-check.json",
            "mission-cable-clearance.json",
            "segment-review.json",
        ):
            copyfile(DEST / n, archive / n)
    info = json.loads((archive / "length-study.json").read_bytes())
    rows = list(csv.DictReader((archive / "span-schedule.csv").open()))
    r = rows[-1]
    assert (int(r["span"]), int(r["branch"])) == (5, 6)
    q = []
    ids = []
    for path in sorted(MISSION.glob("*/mission.json")):
        for move in json.loads(path.read_bytes())["moves"]:
            q.append(move["settled_deg"])
            ids.append(move["id"])
    q = np.array(q)
    all_frames = np.array([LAYOUT.frames(p)[0][::2] for p in q])
    frames = all_frames[:, 4]
    bounds = json.loads((DEST / "fixture-bounds.json").read_bytes())
    candidates = []
    angles = np.linspace(-65, 65, 81)
    src = int(r["source_clock"])
    # Initially screen twelve separated poses, including home and all travel extremes.
    pick = [0]
    for _ in range(11):
        pick.append(int(np.linalg.norm(q[:, None] - q[pick], axis=2).min(1).argmax()))

    def check(cb, length, idx, n, angle, yaw):
        g = geometry(5, src, cb, 6, q[idx, 4], angle, yaw)
        h = solve(g, length)
        pts = (
            curves(g, h, np.linspace(0, 1, n + 1))
            @ frames[idx, :3, :3].transpose(0, 2, 1)
            + frames[idx, None, :3, 3]
        )
        v, sv, _, _ = coefficients(g, np.array([0.0, 0.5, 1.0]))
        # Bound derivative via convex hull of three derivative control points.
        deriv = v + h[:, None, None] * sv
        mid = 2 * deriv[:, 1] - (deriv[:, 0] + deriv[:, 2]) / 2
        bound = np.maximum(
            RADIUS * g[5],
            np.maximum(
                np.linalg.norm(deriv[:, ::2], axis=2).max(1),
                np.linalg.norm(mid, axis=1),
            ),
        ) / (2 * n)
        body_gap = float("inf")
        for joint in range(6):
            f = all_frames[idx, joint]
            local = (pts - f[:, None, :3, 3]) @ f[:, :3, :3]
            rho = np.linalg.norm(local[:, :, :2], axis=2)
            z = local[:, :, 2]
            for radius, z0, z1 in (
                (45, 32.2, 132),
                (76, 132, 139),
                (76, 0, 10),
                (48, 150, 160),
            ):
                d = np.hypot(
                    np.maximum(rho - radius, 0),
                    np.maximum(0, np.maximum(z0 - z, z - z1)),
                )
                body_gap = min(body_gap, float((d.min(1) - bound - OD / 2).min()))
        gap, witness = clearance(pts, bound, bounds)
        return gap, witness, body_gap

    yaw_options = ((0, 0), (45, 0), (-45, 0), (0, 45), (0, -45), (45, -45), (-45, 45))
    for cb, angle, yaw in itertools.product(
        range(4), (25, 40, 55, 70, 90), yaw_options
    ):
        g = geometry(5, src, cb, 6, angles, angle, yaw)
        for length in range(250, 1251, 40):
            if (
                np.max(np.linalg.norm(g[-1] - g[-2], axis=1)) + 2 * g[5] * RADIUS
                >= length
            ):
                continue
            h = solve(g, length)
            if minimum_radius(g, h, 81).min() < MIN_RADIUS + 1:
                continue
            gap, _, body = check(cb, length, np.array(pick), 160, angle, yaw)
            if min(gap, body) > 1:
                candidates.append((length, -gap, cb, angle, yaw))
    from scipy.spatial import cKDTree

    # Include other hanging leads in the choice. A clear post alone cannot
    # distinguish a wrist loop that doubles back into a more proximal span.
    pick = np.array(pick)
    chain_frames = np.array([LAYOUT.frames(q[j])[0][::2] for j in pick])

    def centerlines(row, length, target_clock, angle=90, yaw=(0, 0)):
        span = int(row["span"])
        branch = int(row["branch"])
        g = geometry(
            span,
            int(row["source_clock"]),
            target_clock,
            branch,
            q[pick, span - 1],
            angle,
            yaw,
        )
        pts = curves(g, solve(g, length), np.linspace(0, 1, 241))
        return (
            pts @ chain_frames[:, span - 1, :3, :3].transpose(0, 2, 1)
            + chain_frames[:, span - 1, None, :3, 3]
        )

    others = np.concatenate(
        [
            centerlines(row, float(row["free_length_mm"]), int(row["target_clock"]))
            for row in rows[:-1]
        ],
        axis=1,
    )
    trees = [cKDTree(x) for x in others]
    ranked = []
    for length, _, cb, angle, yaw in candidates:
        paths = centerlines(r, length, cb, angle, yaw)
        gaps = [
            tree.query(x)[0].min() - OD for tree, x in zip(trees, paths, strict=True)
        ]
        ranked.append(
            (
                sum(int(gap < 3) for gap in gaps),
                -min(12, min(gaps)),
                length,
                cb,
                angle,
                yaw,
            )
        )
    tested = []
    for conflicts, neg_margin, length, cb, angle, yaw in sorted(ranked):
        gap, worst, body = check(cb, length, np.arange(len(q)), 160, angle, yaw)
        tested.append(
            dict(
                length_mm=length,
                exit_deg=angle,
                source_yaw_deg=yaw[0],
                target_yaw_deg=yaw[1],
                screen_poses_below_3mm=conflicts,
                minimum_sample_jacket_gap_capped_at_12mm=-neg_margin,
                target_clock=cb,
                fixture_lower_mm=gap,
                joint_envelope_lower_mm=body,
                limiting_part=worst[0],
                operation=ids[worst[1]],
            )
        )
        if min(gap, body) > 1:
            break
    best = tested[-1] if tested else None
    report = dict(
        coarse_passes=len(candidates),
        candidate_checks=tested,
        poses=len(q),
        fixture_parts=len(bounds),
        selected=best
        if best and min(best["fixture_lower_mm"], best["joint_envelope_lower_mm"]) > 1
        else None,
    )
    if not report["selected"]:
        # Retain the post-clearing diagnostic article for CAD and do not release
        # it when the all-joint screen rejects the allowed family.
        cb, angle, length, yaw = 0, 25, 1070, (0, 0)
        gap, worst, body = check(cb, length, np.arange(len(q)), 160, angle, yaw)
        check_points = centerlines(r, length, cb, angle, yaw)
        gaps = [
            tree.query(x)[0].min() - OD
            for tree, x in zip(trees, check_points, strict=True)
        ]
        best = dict(
            target_clock=cb,
            exit_deg=angle,
            length_mm=length,
            source_yaw_deg=0,
            target_yaw_deg=0,
            fixture_lower_mm=gap,
            limiting_part=worst[0],
            operation=ids[worst[1]],
            joint_envelope_lower_mm=body,
            screen_poses_below_3mm=sum(int(v < 3) for v in gaps),
        )
    report["fit_study_candidate"] = best
    report["geometries_considered"] = (
        4 * 5 * len(yaw_options) * len(range(250, 1251, 40))
    )
    (DEST / "wrist-reroute.json").write_text(json.dumps(report, indent=2) + "\n")
    yaw = (best["source_yaw_deg"], best["target_yaw_deg"])
    angle = best["exit_deg"]
    for row in rows:
        row.update(exit_deg=90, source_yaw_deg=0, target_yaw_deg=0)
    cb = best["target_clock"]
    length = best["length_mm"]
    angles = np.r_[np.linspace(-65, 65, 261), q[:, 4]]
    g = geometry(5, src, cb, 6, angles, angle, yaw)
    h = solve(g, length)
    radii = minimum_radius(g, h, 301)
    assert min(radii) >= MIN_RADIUS
    chord = np.linalg.norm(g[1] - g[0], axis=1)[261:]
    r.update(
        exit_deg=angle,
        source_yaw_deg=yaw[0],
        target_yaw_deg=yaw[1],
        free_length_mm=length,
        target_clock=cb,
        minimum_middle_radius_mm=min(radii),
        limiting_joint_deg=angles[np.argmin(radii)],
        max_length_residual_mm=abs(geometry_length(g, h, 64) - length).max(),
        mission_min_chord_mm=chord.min(),
        mission_max_chord_mm=chord.max(),
    )
    info["clocks_quarters"][-1] = cb
    info.update(
        total_interclamp_mm=sum(float(x["free_length_mm"]) for x in rows),
        min_middle_radius_mm=min(float(x["minimum_middle_radius_mm"]) for x in rows),
        max_length_residual_mm=max(float(x["max_length_residual_mm"]) for x in rows),
        distal_revision=best,
    )
    with (DEST / "span-schedule.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=r)
        w.writeheader()
        w.writerows(rows)
    (DEST / "length-study.json").write_text(json.dumps(info, indent=2) + "\n")
    print(best, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", action="store_true")
    if parser.parse_args().extract:
        fixture_bounds()
    else:
        run()
