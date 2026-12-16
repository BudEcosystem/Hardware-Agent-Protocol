"""The same cable restoring torque must reach the holding screen and the simulated drive."""

import mujoco
import numpy as np
import pytest

from joint_mount_chd_harness_loads import LAYOUT, FIELD, CandidateLayout
from joint_mount_chd_loop_budget import LoopBudget
from joint_mount_chd_loop_precision import free_tip
from joint_mount_chd_loop_microscope import ElasticMount
from joint_mount_chd_loop_verify import native_witness
from twin import build


@pytest.fixture(scope="module")
def arm():
    return CandidateLayout.read(LAYOUT)


def test_envelope_matches_native_with_reclocked_cables(arm):
    q = np.vstack((np.zeros(4), np.random.default_rng(12811).uniform(-64, 64, (32, 4))))
    budget = LoopBudget(arm)
    budget.observe(dict(phase="sample"), q)
    assert budget.spanning.tolist() == [3, 2, 1, 0]
    for neutral in (-20, 0, 15):
        mount = ElasticMount(2, 170, branch_k_nm_rad=1.2, root_neutral_deg=neutral)
        model = mujoco.MjModel.from_xml_string(mount.mass_scene(build(arm)[0], arm))
        model.opt.gravity[:] = FIELD
        native = max(
            native_witness(model, angles, depth)[0].max()
            for angles in q
            for depth in (25, 50)
        )
        assert budget.screened_demand(neutral) == pytest.approx(native, abs=1e-10)
        data = mujoco.MjData(model)
        data.qpos[:] = np.radians(q[-1])
        mujoco.mj_forward(model, data)
        np.testing.assert_allclose(
            data.qfrc_spring,
            np.array([3, 2, 1, 0])
            * 1.2
            * np.radians(np.array([neutral, 0, 0, 0]) - q[-1]),
            atol=1e-12,
        )


def test_shifted_root_registers_at_home_and_retains_pose_dependent_windup(arm):
    def sweep(q, neutral):
        op = dict(state="completed", operation_id="one", phase="test")
        return free_tip(arm, [op], [dict(last_screened_output_deg=q)], 1.2, neutral)[
            "worst_radial"
        ]["radial_mm"]

    assert sweep([0] * 4, 15) < 1e-10
    for q in ([50, 20, 10, 0], [-45, 25, -20, 30]):
        assert sweep(q, 0) > 0.01
        assert sweep(q, 15) == pytest.approx(sweep(q, 0), abs=1e-10)


@pytest.mark.parametrize(
    "rate,neutral", [(-1, 0), (float("nan"), 0), (1, 66), (1, float("inf"))]
)
def test_invalid_cable_parameters(rate, neutral):
    with pytest.raises(ValueError):
        ElasticMount(2, 170, branch_k_nm_rad=rate, root_neutral_deg=neutral)
