"""Exercise reversals, motor quantization and a blind loss-of-calibration challenge."""

import csv
from pathlib import Path

import numpy as np
import pytest

from joint_mount_chd_reversal import JointPlay
from joint_mount_chd_reversal_measure import COUNT_ARCMIN, analyze


def test_minor_loop_and_home_registration():
    model = JointPlay([2] * 4, [0, 1, -1, 0])
    history = []
    for a in (0, 0.4, 1, 3, 2.3, 1.1, 0.9, 0, -2, -1.7):
        model.output = model.follow(np.deg2rad(np.full(4, a / 60)), model.output)
        history.append(np.rad2deg(model.output) * 60)
    np.testing.assert_allclose(
        np.asarray(history)[:, 0], [0, 0, 0, 2, 2, 2, 1.9, 1, -1, -1], atol=1e-10
    )
    np.testing.assert_allclose(np.asarray(history)[2], [0, 0, 1, 0], atol=1e-10)
    with pytest.raises(ValueError):
        JointPlay([0, -2, 1, 1], [0] * 4)


def example(path, drift=0):
    rows = []
    for split, targets in (("fit", (-20, 0, 20)), ("check", (-12, 8))):
        for target in targets:
            for direction in (-1, 1):
                for torque in (-8, 0, 8):
                    upstream = target + 0.0008 * torque
                    count = round(upstream * 60 / COUNT_ARCMIN) % 65536
                    # External metrology is independent of the quantized output code.
                    angle = (
                        upstream
                        + np.rad2deg(torque / 13000)
                        + (0.4 - direction * 2 / 2 + (drift if split == "check" else 0))
                        / 60
                    )
                    rows.append(
                        dict(
                            joint_serial="SYNTHETIC-CHD",
                            fixture_id="synthetic-jig",
                            reference_instrument="synthetic-angle",
                            torque_instrument="synthetic-load",
                            run_id=split + "-1",
                            thermal_condition="synthetic-ambient",
                            temperature_c=22.0,
                            target_deg=target,
                            split=split,
                            approach_sign=direction,
                            external_torque_nm=torque,
                            reported_count=count,
                            reference_deg=angle,
                            torque_uncertainty_nm=0.02,
                            reference_uncertainty_arcmin=0.02,
                        )
                    )
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_reversal_measurement_and_held_out_drift(tmp_path):
    path = tmp_path / "measurements.csv"
    example(path)
    a = analyze(path)
    assert a["holdout_consistent"]
    for name, true in (
        ("reversal_width_arcmin", 2),
        ("torsional_stiffness_nm_rad", 13000),
        ("datum_arcmin", 0.4),
    ):
        lo, hi = a[name]
        assert lo < true < hi
    example(path, drift=1.25)
    assert not analyze(path)["holdout_consistent"]
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if r["approach_sign"] == "-1":
            r["target_deg"] = str(float(r["target_deg"]) + 1)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="each target"):
        analyze(path)


if __name__ == "__main__":
    import sys

    example(Path(sys.argv[1]))


def test_fresh_admission_only_commits_completed_load_history():
    import mujoco
    from joint_mount_chd_reversal import reversal_rack

    class Base:
        def __init__(self):
            self.model = mujoco.MjModel.from_xml_string(
                "<mujoco><worldbody>"
                + 4 * '<body><joint/><geom size=".01"/></body>'
                + "</worldbody></mujoco>"
            )

        def screen(self, d, static):
            pass

        def move(self, initial, target):
            state = mujoco.MjData(self.model)
            state.qpos[:] = np.deg2rad(target)
            self.screen(state, None)
            return state

    model = JointPlay([1] * 4, [1] * 4)
    rack = reversal_rack(Base, model, [])()
    zero = [0] * 4
    rack.move(zero, [1] * 4)
    np.testing.assert_array_equal(model.output, 0)
    rack.finish_preview(dict(state="canceled", effect="none", operation_id="canceled"))
    np.testing.assert_array_equal(model.output, 0)
    rack.move(zero, [1] * 4)
    rack.finish_preview(dict(state="completed", effect="confirmed", operation_id="one"))
    np.testing.assert_allclose(np.rad2deg(model.output), 1 - 1 / 60)
    rack.move([1] * 4, zero)
    rack.finish_preview(None)
    np.testing.assert_allclose(np.rad2deg(model.output), 1 - 1 / 60)
    with pytest.raises(ValueError, match="reconciliation"):
        rack.move([1] * 4, zero)


def test_paired_encoders_bound_engaged_flanks_across_direction_changes():
    from joint_mount_chd_reversal import (
        ENCODER_STEP_RAD,
        MOTOR_STEP_RAD,
        encoder_readback,
        flank_interval,
    )

    home = np.array([1, -1, 0, 1])
    width = np.array([12, 2, 4, 0.5])
    model = JointPlay(width, home)
    readings = []
    for target in np.r_[
        np.linspace(0, 4, 1001), np.linspace(4, -4, 2603), np.linspace(-4, -3.999, 10)
    ]:
        u = np.deg2rad(np.array([target, -target, target, -target]))
        model.output = model.follow(u, model.output)
        readings.append(
            (
                np.rint(u / MOTOR_STEP_RAD) * MOTOR_STEP_RAD,
                encoder_readback(model.output),
            )
        )
    bounds = flank_interval(readings)
    assert len(bounds) == 8
    for branch, axis, lo, hi in bounds:
        truth = model.datum[axis] + (2 * branch - 1) * model.half[axis]
        assert lo <= truth <= hi and hi - lo < ENCODER_STEP_RAD / 5
    # A motor traversing a gap without observable load travel cannot identify a flank.
    fixed = [(np.deg2rad(np.full(4, q)), np.zeros(4)) for q in (0, 0.01, 0.02)]
    assert flank_interval(fixed) == []
