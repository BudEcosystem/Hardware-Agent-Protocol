import copy

import numpy as np
import pytest

from joint_mount_chd_shutter_coverage import Excursion
from joint_mount_chd_route_coverage import coverage, integrated_shift
from joint_mount_chd_shutter_coverage import dense_poses


def test_dense_stage_pose_preserves_unseen_excursion_and_settling():
    times = np.arange(8) * 100
    poses = np.zeros((8, 4))
    dial = np.zeros(401)
    dial[126] = 1.15
    dial[375] = -0.9
    trace = dict(axis="stage_y", step_ms=2, dial_deg=dial)
    ticks, positions = dense_poses(times, poses, trace)
    assert (ticks[126], positions[126, 1]) == (252, 1.15)
    assert (ticks[375], positions[375, 1]) == (750, -0.9)
    assert not positions[:, [0, 2, 3]].any()
    dial[50] = 0.2
    with pytest.raises(AssertionError):
        dense_poses(times, poses, trace)


def test_exposure_average_compared_with_direct_integration():
    event = Excursion(0, 20)
    for a, b in [(-2.51, 1.32), (2.5, 7.5), (7, 13), (14.6, 19.6), (19.99, 24.99)]:
        times = np.linspace(a, b, 5001)
        integral = np.trapezoid(event.shift(times), times)
        assert float(integrated_shift(b) - integrated_shift(a)) == pytest.approx(
            integral, abs=2e-7
        )


def test_clock_cannot_certify_a_missing_displaced_or_relabelled_slot():
    frames = [
        dict(
            slot=i,
            sensor_slot=i,
            open_us=i * 10000 + 75,
            close_us=i * 10000 + 5110,
            sensor_due_us=i * 10000,
        )
        for i in range(80)
    ]
    good = coverage(frames, 0)
    assert good["accepted"] and 2 < good["guaranteed_peak_px"] < 3
    missing = frames[:23] + frames[24:]
    bad = coverage(missing, 0)
    assert not bad["accepted"] and bad["guaranteed_peak_px"] < 1
    wrong = copy.deepcopy(frames)
    wrong[17]["sensor_slot"] = 16
    assert not coverage(wrong, 0)["accepted"]


def test_filter_preserves_spatial_ambiguity_and_definite_slip(monkeypatch):
    import joint_mount_chd_dial_registration as registration

    raw = np.zeros((48, 48), np.uint16)
    good = dict(
        peak=0.95,
        credible_min_xy_px=[0, 0],
        credible_max_xy_px=[0, 0],
        state="within window",
    )
    for lo, hi, state, expected in [
        ([0, 0], [0, 0], "unresolved", "within window"),
        ([0, 0], [2, 0], "unresolved", "unresolved"),
        ([2, 0], [3, 0], "displaced", "displaced"),
    ]:
        answers = iter(
            [
                dict(
                    peak=0.88, credible_min_xy_px=lo, credible_max_xy_px=hi, state=state
                ),
                good,
            ]
        )
        monkeypatch.setattr(registration, "register", lambda *args: next(answers))
        assert (
            registration.residual(raw, raw, [0, 0], spatial_confirmation=True)
            == expected
        )
