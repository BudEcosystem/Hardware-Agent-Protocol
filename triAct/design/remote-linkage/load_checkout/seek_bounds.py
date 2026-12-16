"""Screen the registered Gemko beam seek against nominal kinematics, its two stop gaps and an ideal binary seat."""

from pathlib import Path
import hashlib
import json
import math
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))
from triAct.console.remote_optics import SEAT_MM, STEP_DEG
from triAct.design import beam_geometry as b

STOPS = HERE.parent / "beam/review/Stops-and-service.json"


def projection(q):
    """Extend the analytic curve a few degrees solely to quantify metal-stop counterexamples."""
    amplitude = b.CRANK_RADIUS_MM / b.LOWER_Z
    return amplitude * (
        math.sin(math.radians(q + b.CRANK_INDEX_DEG))
        - math.sin(math.radians(b.MIN_ANGLE_DEG + b.CRANK_INDEX_DEG))
    )


def inverse(x):
    v = x * b.LOWER_Z / b.CRANK_RADIUS_MM + math.sin(
        math.radians(b.MIN_ANGLE_DEG + b.CRANK_INDEX_DEG)
    )
    return math.degrees(math.asin(v)) - b.CRANK_INDEX_DEG


def model():
    gaps = json.loads(STOPS.read_text())
    low, high = b.MIN_ANGLE_DEG, b.MAX_ANGLE_DEG
    length = b.selector_travel_mm(high)
    assert (
        max(abs(b.selector_travel_mm(q) - projection(q)) for q in range(-18, 19))
        < 1e-12
    )
    endpoints = {}
    stop_angles = []
    for label, center, sign in [("ocular", 0.0, -1), ("camera", length, 1)]:
        native = gaps["adjustable_stop_negative_controls"][label.title()]
        gap = native["commanded_endpoint_gap_mm"]
        hard = inverse(center + sign * gap)
        assert native["extra_0p14_mm_gap_mm"] > 0 and native["extra_0p22_mm_collision"]
        stop_angles.append(hard)
        inward_edge = center - sign * SEAT_MM

        def signed_offset(x, n):
            return projection(inverse(x) + sign * n * STEP_DEG) - center

        outward = signed_offset(center + sign * SEAT_MM, 1)
        assert sign * outward > gap and abs(signed_offset(inward_edge, 1)) < gap
        endpoints[label] = dict(
            center_mm=center,
            ideal_sensor_half_width_mm=SEAT_MM,
            nominal_metal_gap_mm=gap,
            nominal_sensor_angle_interval_deg=[
                inverse(center - SEAT_MM),
                inverse(center + SEAT_MM),
            ],
            extrapolated_stop_angle_deg=hard,
            one_outward_pulse_from_exact_center_mm=signed_offset(center, 1),
            one_outward_pulse_from_outer_sensor_edge_mm=outward,
            one_pulse_can_cross_stop_from_reported_seat=True,
            one_outward_pulse_from_inner_sensor_edge_mm=signed_offset(inward_edge, 1),
            two_outward_pulses_from_inner_sensor_edge_mm=signed_offset(inward_edge, 2),
            three_outward_pulses_from_inner_sensor_edge_mm=signed_offset(
                inward_edge, 3
            ),
            one_pulse_from_inner_sensor_edge_remaining_stop_clearance_mm=gap
            - sign * signed_offset(inward_edge, 1),
        )
    # cos is positive and decreasing over the entire angular interval including both stop faces.
    derivative_bound = (
        b.CRANK_RADIUS_MM
        / b.LOWER_Z
        * math.cos(math.radians(stop_angles[0] + b.CRANK_INDEX_DEG))
        * math.radians(STEP_DEG)
    )
    room = 2 * SEAT_MM - derivative_bound
    assert room > 0
    grid = {}
    for n in (-2, -1, 0, 1, 2, 38, 40, 41, 42, 43, 44, 45):
        angle = low + n * STEP_DEG
        x = projection(angle)
        grid[n] = dict(
            crank_deg=angle,
            rod_mm=x,
            inside_nominal_range=low <= angle <= high,
            ideal_detected_port=(
                "ocular"
                if abs(x) <= SEAT_MM
                else "camera" if abs(x - length) <= SEAT_MM else None
            ),
        )
    assert (
        grid[0]["ideal_detected_port"] == "ocular"
        and grid[42]["ideal_detected_port"] == "camera"
    )
    assert (
        grid[41]["ideal_detected_port"] is None
        and grid[1]["ideal_detected_port"] is None
    )
    cases = []
    for start, initial, target, sgn in [(-17.69, 0, length, 1), (17.45, length, 0, -1)]:
        angles = [
            start + sgn * n * STEP_DEG
            for n in range(100)
            if low <= start + sgn * n * STEP_DEG <= high
        ]
        residual = min(abs(projection(q) - target) for q in angles)
        assert abs(projection(start) - initial) < SEAT_MM and residual > SEAT_MM
        cases.append(
            dict(
                start_angle_deg=start,
                start_distance_from_initial_seat_mm=abs(projection(start) - initial),
                direction=sgn,
                last_permitted_relative_pulses=sgn * (len(angles) - 1),
                last_angle_deg=angles[-1],
                closest_to_target_mm=residual,
                next_outside_soft_bounds_deg=angles[-1] + sgn * STEP_DEG,
            )
        )
    return dict(
        schema="triact.gemko-beam-seek-geometry/1",
        native_sha256=gaps["native_sha256"],
        stop_receipt_sha256=hashlib.sha256(STOPS.read_bytes()).hexdigest(),
        step_deg=STEP_DEG,
        nominal_crank_range_deg=[low, high],
        stroke_mm=length,
        greatest_one_pulse_fully_inside_nominal_range_mm=projection(low + STEP_DEG),
        conservative_max_pulse_mm_across_metal_stop_interval=derivative_bound,
        total_error_room_in_ideal_sensor_band_mm=room,
        per_boundary_room_if_only_symmetric_error_mm=room / 2,
        endpoints=endpoints,
        nominal_reference_grid=grid,
        unreachable_from_valid_seats=cases,
        assumptions="Rigid monotone transmission, stationary positive binary sensing, no elastic jump, independently registered directional motor bounds. Full sensor bands and terminal locations are synthetic. The extrapolation outside the nominal angle range quantifies collision risk only. Host safe load, overtravel, actual sensor widths, directional lost motion and detection dynamics require measurement. No control policy reads these model internals.",
    )


if __name__ == "__main__":
    result = model()
    out = HERE / "review/beam-seek-bounds.json"
    out.write_text(json.dumps(result, indent=2) + "\n")
    print("PASS", out)
