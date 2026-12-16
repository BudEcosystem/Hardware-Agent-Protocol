import pytest

from chd25_dial_trace import reduce_trace


@pytest.mark.parametrize("direction", [-1, 1])
def test_opposed_gauges_and_downstream_motion(direction):
    config = dict(
        station="focus",
        instrument_left="gauge A",
        instrument_right="gauge B",
        shaft_reference="shaft encoder",
        tare_reference="tare trace",
        direction=direction,
        left_radius_mm=70,
        right_radius_mm=70,
        radius_error_mm=0.1,
        gauge_error_N=0.02,
        angle_error_deg=1,
        tare_Nm=0.01,
        tare_error_Nm=0.001,
        motion_threshold_deg=0.2,
    )
    samples = [
        dict(
            t_s=i * 0.01,
            shaft_deg=direction * angle,
            left_N=f,
            right_N=f + 1,
            left_tangent_error_deg=0,
            right_tangent_error_deg=0,
        )
        for i, (angle, f) in enumerate(
            zip([0, 0, 0.04, 0.21, 0.23, 0.25], [0, 1, 2, 1.5, 1, 1])
        )
    ]
    result = reduce_trace(samples, config)
    assert result["first_sustained_motion_s"] == 0.03
    assert result["peak_torque_along_turn_Nm"] == pytest.approx(0.34)
    assert result["peak_interval_Nm"][0] < 0.34 < result["peak_interval_Nm"][1]
    assert result["maximum_in_plane_side_force_N"] == pytest.approx(1)
    for s in samples:
        s["shaft_deg"] = 0
    with pytest.raises(ValueError, match="No sustained"):
        reduce_trace(samples, config)
