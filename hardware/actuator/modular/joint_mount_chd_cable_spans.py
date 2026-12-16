"""Necessary free-span lengths for a specified CHD power-cable dress at both clamps."""

import csv
import itertools
import json
from pathlib import Path

import numpy as np

from joint_mount_chd_terminal_bus import digest, routes
from kit import Layout, transform

BASE = Path(__file__).resolve().parent / "generated/post-mount"
CLAMP = BASE / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
OUT = CLAMP / "cable-spans"
JACKET_MM = 6.30
DEFAULT_RADIUS = 8 * JACKET_MM
GRIP_MM = 18


def projection_bound(chord, start_tangent, end_tangent, radius):
    """Shortest possible length consistent with turning-rate and chord projection.

    For any arc coordinate s, the tangent angle from the chord is at least
    max(0, alpha-s/R, beta-(L-s)/R). Integrate the cosine of this envelope
    and invert for L. Independently bound the total change in tangent.
    """
    distance = np.linalg.norm(chord, axis=-1)
    if radius <= 0 or np.any(distance <= 0):
        raise ValueError("expected positive radius and distinct endpoints")
    direction = chord / distance[..., None]

    def angle(u, v):
        return np.arccos(np.clip(np.sum(u * v, axis=-1), -1, 1))

    alpha = angle(start_tangent, direction)
    beta = angle(end_tangent, direction)
    total = alpha + beta
    sine_sum = np.sin(alpha) + np.sin(beta)
    deficit = sine_sum - distance / radius
    separated = distance + radius * (total - sine_sum)
    overlapping = radius * (total - 2 * np.arcsin(np.clip(deficit / 2, 0, 1)))
    return np.maximum.reduce(
        np.broadcast_arrays(
            distance,
            radius * angle(start_tangent, end_tangent),
            np.where(deficit <= 0, separated, overlapping),
        )
    )


def endpoints(relative, q, lane, clocks, radius):
    """Both quarter bends start at nominal clamp faces. Return their remote tips."""
    source, target = (transform(roll_z=90 * c) for c in clocks)
    target = relative @ target
    x = -15 + 10 * (lane - 1)
    start_tip = source @ [x, 64 + radius, 75 + radius, 1]
    end_tip = target @ [x, 64 + radius, 57 - radius, 1]
    cos, sin = np.cos(q), np.sin(q)

    def rotate(point):
        x, y, z = point[:3]
        return np.stack(
            [cos * x - sin * y, sin * x + cos * y, np.full_like(q, z)], axis=-1
        )

    return rotate(end_tip) - start_tip[:3], source[:3, 1], -rotate(target[:3, 1])


def screen(relative, q, lane, clocks, radius):
    chord, start, end = endpoints(relative, q, lane, clocks, radius)
    return np.pi * radius + projection_bound(chord, start, end, radius)


def run():
    OUT.mkdir(exist_ok=True)
    layout_file = BASE / "layout.json"
    layout = Layout.read(layout_file)
    branches = routes(json.loads(layout_file.read_bytes()))
    # Compare adjacent lengths with identical cabinet and terminal allowances.
    allowance = 1000 * np.diff([b.one_way_m for b in branches]) - GRIP_MM
    joint_indices = [b.module_index for b in branches]
    frames = np.array(layout.frames([0] * layout.axes)[0])[joint_indices]
    relative = np.linalg.inv(frames[:-1]) @ frames[1:]
    traces = CLAMP / "bench-motion/traces.npz"
    records = CLAMP / "bench-motion/records.json"
    q = np.load(traces)["q"]
    segments = json.loads(records.read_bytes())["segments"]
    offsets = [s["offset"] for s in segments]
    assert sum(s["samples"] for s in segments) == len(q)

    rows = []
    for span, frame in enumerate(relative):
        angles, index = np.unique(q[:, span], return_index=True)
        for clocks in itertools.product(range(4), repeat=2):
            for lane in range(span + 2, 5):
                bounds = screen(frame, angles, lane, clocks, DEFAULT_RADIUS)
                i = np.argmax(bounds)
                tick = int(index[i])
                segment = segments[np.searchsorted(offsets, tick, side="right") - 1]
                rows.append(
                    dict(
                        span=span + 1,
                        branch=lane,
                        source_clock=clocks[0],
                        end_clock=clocks[1],
                        free_allocation_mm=float(allowance[span]),
                        lower_bound_mm=float(bounds[i]),
                        tick=tick,
                        angle_deg=float(np.rad2deg(angles[i])),
                        mode=segment["mode"],
                        phase=segment["phase"],
                        operation_id=segment["operation_id"],
                    )
                )
    with (OUT / "clock-pairs.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    indexed = {
        (r["span"], r["branch"], r["source_clock"], r["end_clock"]): r for r in rows
    }

    def arrangement(clocks):
        lanes = []
        for branch in (2, 3, 4):
            spans = [
                indexed[s + 1, branch, clocks[s], clocks[s + 1]]
                for s in range(branch - 1)
            ]
            lengths = [r["lower_bound_mm"] for r in spans]
            lanes.append(
                dict(
                    branch=branch,
                    span_lower_bounds_mm=lengths,
                    sum_lower_bound_mm=sum(lengths),
                    sum_free_allocation_mm=float(sum(allowance[: branch - 1])),
                    extra_if_existing_span_allocations_retained_mm=sum(
                        max(0, r["lower_bound_mm"] - r["free_allocation_mm"])
                        for r in spans
                    ),
                )
            )
        return dict(
            clocks=list(clocks),
            branches=lanes,
            largest_span_shortfall_mm=max(
                max(
                    length - allowance[i]
                    for i, length in enumerate(row["span_lower_bounds_mm"])
                )
                for row in lanes
            ),
        )

    arrangements = sorted(
        (arrangement(c) for c in itertools.product(range(4), repeat=4)),
        key=lambda row: (row["largest_span_shortfall_mm"], row["clocks"]),
    )
    with (OUT / "arrangements.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "J1_quarter",
                "J2_quarter",
                "J3_quarter",
                "J4_quarter",
                "worst_span_lower_bound_minus_allocation_mm",
            ]
        )
        for item in arrangements:
            writer.writerow([*item["clocks"], item["largest_span_shortfall_mm"]])
    sensitivity = {}
    for ratio in [6, 8, 10]:
        spans = []
        for s in range(3):
            angles = np.unique(q[:, s])
            spans.append(
                max(
                    float(
                        screen(
                            relative[s], angles, lane, (0, 0), ratio * JACKET_MM
                        ).max()
                    )
                    for lane in range(s + 2, 5)
                )
            )
        sensitivity[f"{ratio}D"] = spans
    result = dict(
        model="Two outward quarter circles in local YZ; +Z travel through each grip; maximum curvature 1/R everywhere.",
        jacket_diameter_mm=JACKET_MM,
        assumed_centerline_radius_mm=DEFAULT_RADIUS,
        grip_mm=GRIP_MM,
        samples=len(q),
        unique_load_angles=[len(np.unique(a)) for a in q.T[:3]],
        sha256={
            str(p.relative_to(BASE)): digest(p) for p in [layout_file, traces, records]
        },
        free_allocation_mm=allowance.tolist(),
        installed=arrangement((0, 0, 0, 0)),
        minimax_length_candidate=arrangements[0],
        arrangements_not_excluded_by_length=sum(
            1 for r in arrangements if r["largest_span_shortfall_mm"] <= 0
        ),
        installed_radius_sensitivity_mm=sensitivity,
    )
    (OUT / "study.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
