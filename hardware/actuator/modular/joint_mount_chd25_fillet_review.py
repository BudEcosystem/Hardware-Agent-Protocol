"""Verify chosen routes against the dated microscope readbacks and intermediate commands."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_fillet_fit import (
    SLOTS,
    MISSION,
    LAYOUT,
    OD,
    R,
    recorded,
    world_path,
    native,
    matrix,
)
from joint_mount_chd25_power_spans import geometry, solve, coefficients


def sample_errors(c, q, v, n):
    i, b, ca, cb, *design = c
    if len(design) == 1:
        g = geometry(i, ca, cb, b, q[:, i - 1])
        h = solve(g, design[0])
        _, _, a, s = coefficients(g, np.array([0.0, 1.0]))
        return np.maximum(
            R * (1 - np.cos(g[5] / (6 * n))),
            np.linalg.norm(a + h[:, None, None] * s, axis=2).max(1)
            / (8 * (3 * n) ** 2),
        )
    from joint_mount_chd25_fillet_route import rounded

    _, _, _, angle, _ = rounded(v)
    return R * (1 - np.cos(np.maximum(np.pi / 2, angle.max(axis=1)) / (2 * n)))


def samples(records, q, pitch):
    last_case = None
    last = None
    for (case, op, _), end in zip(records, q, strict=True):
        if last_case != case:
            last = np.zeros(6)
            yield case, op, "initial", last
        steps = max(1, int(np.ceil(np.max(np.abs(end - last)) / pitch)))
        for step in range(1, steps + 1):
            yield (
                case,
                op,
                "stop" if step == steps else "transit",
                last + (end - last) * (step / steps),
            )
        last_case, last = case, end


def check_poses(selected, qs, n, fn, envelope):
    from joint_mount_chd25_fillet_route import body_gap, extra_hardware_gap

    clocks = [
        selected[0][2],
        *[next(c[3] for c in selected if c[0] == i) for i in range(1, 6)],
    ]
    group = np.arange(len(selected), dtype=np.int32)
    rows = []
    frames = np.array([LAYOUT.frames(x)[0][::2] for x in qs])
    worlds = []
    errors = []
    bodies = []
    fixtures = []
    for c in selected:
        pts, cover, v = world_path(c, qs, frames, n)
        worlds.append(pts)
        errors.append(sample_errors(c, qs, v, n))
        extra = extra_hardware_gap(pts, frames, cover, c, clocks, n)
        bodies.append(np.minimum(body_gap(pts, frames, cover), extra))
        # Per-pose distance to each fixed component's enclosing box.
        # Subtract the half-sample cover and cable radius.
        low, high = pts.min(1), pts.max(1)
        fg = np.full(len(qs), np.inf)
        for lo, hi in envelope.values():
            outer = (
                np.linalg.norm(np.maximum(0, np.maximum(low - hi, lo - high)), axis=1)
                - cover
                - OD / 2
            )
            idx = np.flatnonzero(outer < fg)
            if len(idx):
                dd = (
                    np.linalg.norm(
                        np.maximum(0, np.maximum(pts[idx] - hi, lo - pts[idx])),
                        axis=2,
                    ).min(1)
                    - cover[idx]
                    - OD / 2
                )
                fg[idx] = np.minimum(fg[idx], dd)
        fixtures.append(fg)
    worlds = np.array(worlds)
    errors = np.array(errors)
    for k, pose in enumerate(qs):
        chord = matrix(fn, worlds[:, k], group, 24.0)
        assert chord.min() < 24.0, "pair upper bound is capped"
        margin = errors[:, k, None] + errors[None, :, k]
        low = chord - OD - margin
        high = chord - OD + margin
        a, b = np.unravel_index(low.argmin(), low.shape)
        rows.append(
            dict(
                pose_deg=pose.tolist(),
                jacket_lower_mm=float(low.min()),
                jacket_upper_mm=float(high.min()),
                pair=[SLOTS[a], SLOTS[b]],
                fixture_lower_mm=float(np.min(np.array(fixtures)[:, k])),
                body_envelope_lower_mm=float(np.min(np.array(bodies)[:, k])),
            )
        )
    return rows


def review(file, pitch=2.0, n=32):
    from joint_mount_chd25_fillet_route import (
        rounded,
        fixed_length,
        ports,
        radial_direction,
    )
    from joint_mount_chd25_power_spans import DEST

    records, q = recorded()
    selected = json.loads(file.read_bytes())["rows"]
    assert [tuple(c[:2]) for c in selected] == SLOTS
    refs = {
        p.parent.name: sha256(p.read_bytes()).hexdigest()
        for p in MISSION.glob("*/mission.json")
    }
    envelope = json.loads((DEST / "fixture-bounds.json").read_bytes())
    angle = np.linspace(-65, 65, 521)
    gstats = []
    for i, b, ca, cb, *spec in selected:
        if len(spec) > 1:
            length, yaw, *shape = spec
            v = fixed_length(
                ports(i, b, (ca, cb), angle),
                radial_direction(yaw, angle),
                shape,
                length,
            )
            actual, straight, *_ = rounded(v)
            gstats.append(
                dict(
                    span=i,
                    branch=b,
                    min_tangent_segment_mm=float(straight.min()),
                    max_length_residual_mm=float(abs(actual - length).max()),
                )
            )
    assert all(
        x["min_tangent_segment_mm"] > 0 and x["max_length_residual_mm"] < 0.001
        for x in gstats
    )
    stream = list(samples(records, q, pitch))
    rows = []
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        for begin in range(0, len(stream), 48):
            subset = stream[begin : begin + 48]
            qs = np.array([x[-1] for x in subset])
            calculated = check_poses(selected, qs, n, fn, envelope)
            for r, (case, op, label, _) in zip(calculated, subset, strict=True):
                rows.append(dict(case=case, operation=op, point=label, **r))
    report = dict(
        source_missions=refs,
        selection_sha256=sha256(file.read_bytes()).hexdigest(),
        maximum_joint_step_deg=pitch,
        curve_intervals_per_piece=n,
        length_extent_deg=[-65, 65],
        angle_step_deg=0.25,
        length_sweep=gstats,
        checks={},
    )
    for k, include in [
        ("stops", lambda r: r["point"] == "stop"),
        ("all_samples", lambda r: True),
    ]:
        points = [r for r in rows if include(r)]
        report["checks"][k] = dict(
            count=len(points),
            proven_pair_clear=sum(r["jacket_lower_mm"] > 0 for r in points),
            confirmed_pair_hit=sum(r["jacket_upper_mm"] < 0 for r in points),
            worst_pair=min(points, key=lambda r: r["jacket_lower_mm"]),
            minimum_fixture_lower_mm=min(r["fixture_lower_mm"] for r in points),
            minimum_body_envelope_lower_mm=min(
                r["body_envelope_lower_mm"] for r in points
            ),
        )
    report["rows"] = rows
    file.with_name(file.stem + "-replay.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        file.name,
        {
            k: (
                v["count"],
                v["proven_pair_clear"],
                round(v["worst_pair"]["jacket_lower_mm"], 3),
                round(v["minimum_fixture_lower_mm"], 3),
                round(v["minimum_body_envelope_lower_mm"], 3),
            )
            for k, v in report["checks"].items()
        },
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("selection", type=Path)
    parser.add_argument("--pitch", type=float, default=2.0)
    args = parser.parse_args()
    review(args.selection, args.pitch)
