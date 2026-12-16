import numpy as np
import pytest

from joint_mount_chd_focus_return import approach


def sweep(scores):
    command = np.arange(-60, 61, 20)
    actual = command - 1.364
    return [
        dict(dial_deg=x, signal_dn=v) for x, v in zip(actual, scores, strict=True)
    ], command


def test_repeat_coarse_plane_by_same_approach_and_interpolate_fine_target():
    s, c = sweep([2, 3, 4, 32, 250, 2500, 600])
    p = approach(s, c, 39.243, "survey", 64)
    assert p["goal_deg"] == pytest.approx(38.636)
    assert (p["below_deg"], p["command_deg"]) == (20, 40)
    p = approach(s, c, 35.401, "refine", 64)
    assert p["command_deg"] == pytest.approx(36.765)
    assert p["below_deg"] == 20


@pytest.mark.parametrize(
    "scores",
    [[0] * 7, list(range(7)), [80, 40, 20, 10, 10, 5, 2], [0, 1, 0, 7, 3, 2, 0]],
)
def test_only_a_measurable_bracket_can_request_a_second_approach(scores):
    s, c = sweep(scores)
    assert approach(s, c, 31, "survey", 64) is None


def test_measured_sequence_and_limits_gate_second_approach():
    s, c = sweep([2, 3, 4, 32, 250, 2500, 600])
    assert approach(s, c, 39, "survey", 25) is None
    assert approach(s, c, 90, "refine", 65) is None
    s[2]["dial_deg"] = s[1]["dial_deg"]
    assert approach(s, c, 30, "refine", 65) is None
