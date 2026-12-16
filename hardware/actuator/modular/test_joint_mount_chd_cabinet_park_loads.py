"""Check the installed hold-load calculation against a horizontal pendulum."""

import mujoco
import numpy as np
import pytest

from joint_mount_chd_cabinet_park_loads import endpoint_load, motion_summary
from joint_mount_chd_clamp_motion import DT


@pytest.fixture
def pendulum():
    model = mujoco.MjModel.from_xml_string("""
        <mujoco><compiler angle="radian"/><worldbody><body name="flange">
          <joint axis="0 1 0" stiffness="2" springref="0.1"/>
          <inertial pos="0.2 0 0" mass="3" diaginertia=".01 .02 .02"/>
          <site name="tcp" pos=".4 0 0"/>
        </body></worldbody></mujoco>""")
    return model, mujoco.MjData(model)


def test_endpoint_matches_physical_lever_and_spring(pendulum):
    model, data = pendulum
    row = endpoint_load(model, data, [0.0])
    expected = -3 * 9.81 * 0.2 - 0.2
    assert row["rest_torque_nm"] == pytest.approx([expected])
    assert row["max_over_10n_force_nm"] == pytest.approx(
        [abs(expected) + 10 * np.hypot(0.4, 0.05)]
    )


def test_segment_clock_and_work(pendulum):
    m, d = pendulum
    samples = np.linspace(0, 0.1, 101)[:, None]
    result = motion_summary(m, d, [samples[:41], samples[40:]], samples[0])
    analytical = -3 * 9.81 * 0.2 * np.cos(samples[:, 0]) + 2 * (samples[:, 0] - 0.1)
    assert result["seconds"] == pytest.approx(100 * DT)
    expected = np.sum((analytical[1:] ** 2 + analytical[:-1] ** 2) / 2) * DT
    assert result["rest_torque_squared_integral_nm2_s"] == pytest.approx([expected])
    assert result["shaft_work_j"] == pytest.approx(
        -3 * 9.81 * 0.2 * np.sin(0.1) - 0.01, abs=1e-6
    )
