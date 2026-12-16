"""Signed electrical work, non-sinking supply, channel polarity and energy headroom."""

import numpy as np
import pytest
from joint_mount_chd_dc_bus import storage, report, sink_requirement, dc_increments
from joint_mount_chd_dc_capture import analyze
from joint_mount_chd_dc_agent import disposition


def test_opposing_joints_share_at_each_tick_before_any_rectification():
    w = np.array([[-4.0, 3.0, 0.0, 0.0], [1.0, -1.0, 0.0, 0.0]])
    np.testing.assert_equal(dc_increments(w, 0.1), [-1.0, 0.0])
    np.testing.assert_allclose(
        dc_increments(w, 0.1, 0.75, 0.5, 1), [2.4, 1 / 0.75 - 0.5 + 0.4]
    )


def test_source_floor_reuses_energy_between_operations():
    w = np.array([-2.0, 1.0, -5.0, 9.0, -4.0])
    np.testing.assert_equal(storage(w), [0.0, 2.0, 1.0, 6.0, 0.0, 4.0])
    r = report(w, 1)
    assert (
        r["peak_window_ticks"] == [0, 3]
        and r["peak_stored_j"] == 6
        and r["gross_net_return_j"] == 11
    )
    assert (
        abs(sink_requirement(np.array([-1.0, -1.0]), 1, 2 / (52**2 - 48**2), 52) - 0.5)
        < 1e-12
    )


@pytest.mark.parametrize(
    "work", [[], [[np.nan]], [[np.inf]], [[True], [np.inf]], np.ones((1, 2, 3))]
)
def test_invalid_work(work):
    with pytest.raises(ValueError):
        dc_increments(work, 0.2)


def test_capture_prefix_balance_detects_polarity_despite_equal_terminal_voltage():
    t = np.linspace(0, 2, 201)
    v = 48 + np.minimum(t, 2 - t)
    # C=1 F and a ramp slope of 1 V/s. Include both samples of the current transition (trapezoidal turn).
    cap = np.sign(1.0 - t)
    j1 = np.ones_like(t) * 0.2
    shunt = np.ones_like(t) * 0.1
    rows = np.column_stack([t, v, cap + j1 + shunt, j1, t * 0, t * 0, t * 0, shunt])
    good = analyze(rows, 1)
    assert abs(good["final_balance_error_j"]) < 1e-10
    bad = rows.copy()
    bad[:, 2] -= np.sin(np.pi * t)
    spec = analyze(bad, 1)
    assert (
        abs(spec["final_balance_error_j"]) < 1e-10
        and spec["max_prefix_balance_error_j"] > 30
    )


@pytest.mark.parametrize(
    "mutation", ["skipped_col", "time_reverse", "nan", "negative_voltage"]
)
def test_reject_invalid_capture(mutation):
    rows = np.array([[0, 48, 0, 0, 0, 0, 0, 0], [1, 48, 0, 0, 0, 0, 0, 0]], float)
    if mutation == "skipped_col":
        rows = rows[:, :-1]
    elif mutation == "time_reverse":
        rows[1, 0] = 0
    elif mutation == "nan":
        rows[1, 2] = np.nan
    else:
        rows[0, 1] = -1
    with pytest.raises(ValueError):
        analyze(rows, 0.0022)


def test_fault_review_prioritizes_invalid_channels_over_voltage():
    assert (
        disposition(dict(max_prefix_balance_error_j=0.007, peak_link_v=60))
        == "reacquire_channels"
    )
    assert (
        disposition(dict(max_prefix_balance_error_j=0.003, peak_link_v=52.06))
        == "hold_overvoltage"
    )
    assert (
        disposition(dict(max_prefix_balance_error_j=0.003, peak_link_v=52.00))
        == "record_within_test_band"
    )


@pytest.mark.parametrize(
    "error,peak,result",
    [
        (0.005, 52.0, "record_within_test_band"),
        (0.005001, 50.0, "reacquire_channels"),
        (0.005, 52.051, "hold_overvoltage"),
    ],
)
def test_device_disposition_uses_full_precision_and_measurement_priority(
    error, peak, result
):
    from joint_mount_chd_dc_review import expected

    assert expected(dict(max_prefix_balance_error_j=error, peak_link_v=peak)) == result


@pytest.mark.parametrize("duration,gap", [(0.95, 0.0002), (1.0, 0.003)])
def test_partial_or_sparse_capture_requires_new_acquisition(duration, gap):
    from joint_mount_chd_dc_capture import require_coverage

    with pytest.raises(ValueError):
        require_coverage(dict(duration_s=duration, maximum_interval_s=gap), 1.0, 0.0002)


def test_six_axis_wrist_currents_survive_capture_round_trip(tmp_path):
    from joint_mount_chd_dc_capture import columns, load

    # J5 delivers 48 W to J6 through the same link for one second.
    p = tmp_path / "capture.csv"
    header = ",".join(columns(6))
    p.write_text(header + "\n0,48,0,0,0,0,0,-1,1,0\n1,48,0,0,0,0,0,-1,1,0\n")
    rows = load(p, axis_count=6)
    stats = analyze(rows, 0.0022, axis_count=6)
    assert stats["drive_signed_input_j"] == [0, 0, 0, 0, -48, 48]
    assert stats["max_prefix_balance_error_j"] == stats["peak_common_return_w"] == 0
    with pytest.raises(ValueError, match="channel names"):
        load(p)
    p.write_text(p.read_text().replace("j5_a,j6_a", "j6_a,j5_a"))
    with pytest.raises(ValueError, match="channel names"):
        load(p, axis_count=6)
