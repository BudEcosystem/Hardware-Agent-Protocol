"""Dimensioned tool-side terminal bank and cable takeoff in millimetres, in the arm base frame."""

import csv
import json
import numpy as np
from joint_mount_chd_cabinet import CABINET_ALLOWANCE, LANES, PathEdge
from joint_mount_chd_cabinet_guide import DEST as GUIDED, route as outer_route
from joint_mount_chd_cable_spans import DEFAULT_RADIUS, OUT

DEST = GUIDED / "cabinet-terminals"
PLATE_Z = -12.0
PITCH = 5.15  # Width in the supplier STEP. The datasheet rounds this to 5.2.
FACE_Z = PLATE_Z + 7.5 + 29.25
BREAKOUT_X = -380.0
FAN_RUN = 35.0
BEND = 32.0
PORT_X = BREAKOUT_X - FAN_RUN - BEND
PORT_OFFSET = 5.6  # center of near wire mouth on the STEP length axis
RAIL_X = PORT_X - (24.0 - PORT_OFFSET)
CORE_OD = 2.4  # Installation assumption for the insulated single core
CORE_SPACING = 2.7
PIN = 10.0
COLLAR = 6.0
NEG_X = np.array([-1.0, 0.0, 0.0])
DOWN = np.array([0.0, 0.0, -1.0])


def center_y(i, pitch=PITCH):
    return (i - 3.5) * pitch


def core_path(i, setback=0, pitch=PITCH):
    """Two tangent arcs fan each exposed core; one downward arc ends with a straight approach."""
    if not 0 <= i < 8:
        raise ValueError("expected one of eight terminal positions")
    start_y = LANES[i // 2] + (-1 if i % 2 == 0 else 1) * CORE_SPACING / 2
    end_y = center_y(i, pitch)
    start = np.array([BREAKOUT_X, start_y, 66.0])
    off = end_y - start_y
    # Equal and opposite circular arcs, ending parallel to the jacketing.
    theta = 2 * np.arctan2(abs(off), FAN_RUN)
    normal = np.array([0.0, np.sign(off), 0.0])
    edges = []
    if theta:
        radius = FAN_RUN / (2 * np.sin(theta))
        first = PathEdge(start, NEG_X, normal, radius * theta, radius)
        second = PathEdge(
            first.at(1),
            first.end_tangent(),
            np.sin(theta) * NEG_X - np.cos(theta) * normal,
            radius * theta,
            radius,
        )
        edges.extend([first, second])
    else:
        edges.append(PathEdge(start, NEG_X, DOWN, FAN_RUN))
    if setback:
        if setback < 0:
            raise ValueError("negative setback")
        edges.append(PathEdge(edges[-1].at(1), NEG_X, DOWN, setback))
    bend = PathEdge(edges[-1].at(1), NEG_X, DOWN, BEND * np.pi / 2, BEND)
    edges.extend([bend, PathEdge(bend.at(1), DOWN, NEG_X, bend.at(1)[2] - FACE_Z)])
    return edges


def allocation(i, setback=0, pitch=PITCH):
    path = core_path(i, setback, pitch)
    outer = outer_route(LANES[i // 2])
    space = CABINET_ALLOWANCE - sum(e.length for e in outer)
    jacket = outer[-1].at(1)[0] - BREAKOUT_X
    free = sum(e.length for e in path)
    required = jacket + free + PIN
    return dict(
        terminal=i + 1,
        branch=f"J{i // 2 + 1}",
        polarity="feed" if i % 2 == 0 else "return",
        entry_y_mm=center_y(i, pitch),
        internal_budget_mm=space,
        jacket_to_breakout_mm=jacket,
        core_breakout_to_mouth_mm=free,
        inserted_length_mm=PIN,
        internal_required_mm=required,
        remaining_mm=space - required,
    )


def qualify(profile, samples):
    """Report installation evidence for each distinct cable region before allowing simulated motion."""
    for k in ("fixed_min_mm", "moving_min_mm"):
        if not np.isfinite(profile[k]) or profile[k] <= 0:
            raise ValueError("a positive finite minimum radius is required")
    if not samples or not all(np.isfinite(v) and v > 0 for _, v in samples):
        raise ValueError("insufficient route geometry")
    failures = [name for name, r in samples if r < profile["moving_min_mm"] - 1e-8]
    fixed = min(e.radius for e in outer_route(0) if e.radius)
    return dict(
        profile=profile,
        fixed_minimum_as_drawn_mm=fixed,
        fixed_ok=fixed >= profile["fixed_min_mm"],
        moving_checks_mm=dict(samples),
        rejected_moving_spans=failures,
        accepted=bool(not failures and fixed >= profile["fixed_min_mm"]),
    )


LAPP_0029610 = dict(name="LAPP 0029610", fixed_min_mm=25.2, moving_min_mm=63.0)


def archived_spans():
    """Read end and changing arc radii of all six enrolled moving spans."""
    samples = []
    for joint, directory, radius_key, lanes in (
        ("J1", "root", "minimum_central_radius_mm", (2, 3, 4)),
        ("J2", "middle", "middle_radius_min_mm", (3, 4)),
    ):
        report = json.loads((OUT / directory / "routes.json").read_text())
        if tuple(row["parameters"]["lane"] for row in report["leads"]) != lanes:
            raise ValueError(f"incomplete {joint} route coverage")
        for row in report["leads"]:
            name = f"{joint} lane {row['parameters']['lane']}"
            samples.extend(
                [
                    (name + " end arcs", DEFAULT_RADIUS),
                    (name + " changing arcs", row[radius_key]),
                ]
            )
    distal = json.loads((OUT / "distal-shape.json").read_text())
    if distal["lane"] != 4:
        raise ValueError("incomplete J3 route coverage")
    samples.extend(
        [
            ("J3 lane 4 end arcs", distal["radius_mm"]),
            ("J3 lane 4 changing arcs", distal["minimum_middle_arc_radius_mm"]),
        ]
    )
    return samples


def run():
    DEST.mkdir(parents=True, exist_ok=True)
    rows = [allocation(i) for i in range(8)]
    with (DEST / "wire-schedule.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    centered = min(r["remaining_mm"] for r in rows)
    setback = min(allocation(i, 40)["remaining_mm"] for i in range(8))
    assert centered > 30 and setback < 0
    result = dict(
        budget_minimum_mm=centered,
        negative_control_40mm_setback_remaining_mm=setback,
        pitch_5p2_minimum_mm=min(
            allocation(i, pitch=5.2)["remaining_mm"] for i in range(8)
        ),
        cable_check=qualify(LAPP_0029610, archived_spans()),
    )
    (DEST / "routing.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
