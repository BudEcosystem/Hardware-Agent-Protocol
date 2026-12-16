"""Cross-check cut sensors with independently differentiated body momenta."""

import mujoco
import numpy as np
import pytest

from joint_mount_motion import BUILD
from joint_mount_reactions import Instrument, station_loads, R
from kit import Layout
from seam_service_loads import shares
from twin import Twin


def jacobians(model, q):
    d = mujoco.MjData(model)
    d.qpos[:] = q
    mujoco.mj_forward(model, d)
    jac = np.empty((model.nbody, 2, 3, model.nv))
    for i in range(model.nbody):
        mujoco.mj_jacBodyCom(model, d, jac[i, 0], jac[i, 1], i)
    return d, jac


@pytest.mark.parametrize("spatial", [False, True])
def test_every_cut_matches_com_acceleration_and_angular_momentum(spatial):
    layout = Layout.read((BUILD / "six-axis" if spatial else BUILD) / "layout.json")
    sensor = Instrument(layout)
    m = sensor.model
    q, v, a = np.random.default_rng(624).uniform(-0.65, 0.65, (3, m.nv))
    actual = sensor.observe(q, v, a).copy()
    state, jac = jacobians(m, q)
    eps = 1e-5
    _, after = jacobians(m, q + eps * v)
    _, before = jacobians(m, q - eps * v)
    acceleration = jac @ a + ((after - before) / (2 * eps)) @ v
    omega = (jac @ v)[:, 1]
    axes = state.ximat.reshape(-1, 3, 3)
    inertia = (axes * m.body_inertia[:, None, :]) @ axes.transpose(0, 2, 1)
    angular_rate = np.einsum("bij,bj->bi", inertia, acceleration[:, 1]) + np.cross(
        omega, np.einsum("bij,bj->bi", inertia, omega)
    )
    force = m.body_mass[:, None] * (m.opt.gravity - acceleration[:, 0])
    for name, site, reading in zip(sensor.cuts, sensor.sites, actual, strict=True):
        descendant = set([m.body(name).id])
        for i in range(1, m.nbody):
            if m.body_parentid[i] in descendant:
                descendant.add(i)
        ids = list(descendant)
        moment = (
            np.cross(state.xipos[ids] - state.site_xpos[site], force[ids])
            - angular_rate[ids]
        )
        frame = state.site_xmat[site].reshape(3, 3)
        expected = np.r_[force[ids].sum(axis=0) @ frame, moment.sum(axis=0) @ frame]
        np.testing.assert_allclose(reading, expected, atol=1e-8)
    original = Twin(layout)
    d = original.state(np.degrees(q))
    d.qvel[:] = v
    d.qacc[:] = a
    mujoco.mj_inverse(original.model, d)
    np.testing.assert_allclose(sensor.data.qfrc_inverse, d.qfrc_inverse, atol=2e-6)
    assert m.body_mass.sum() == pytest.approx(original.model.body_mass.sum(), abs=1e-8)


def test_force_and_couple_envelope_contains_independent_wrench_shares():
    rng = np.random.default_rng(69)
    lever = rng.uniform(-0.6, 0.6, (2, 3))
    wrench = rng.uniform(-80, 80, 6)
    bounds = station_loads(wrench, lever, 10.0, 0.02)
    weights = np.linspace(0, 1, 501)[:, None]
    points = lever[0] * weights + lever[1] * (1 - weights)
    f = rng.normal(size=points.shape)
    f *= 10 / np.linalg.norm(f, axis=1)[:, None]
    t = rng.normal(size=points.shape)
    t *= 0.02 / np.linalg.norm(t, axis=1)[:, None]
    applied = shares(wrench[:3] + f, wrench[3:] + np.cross(points, f) + t, radius_m=R)
    assert np.all(applied[..., 2] <= bounds[:, 0] + 1e-10)
    assert np.all(-applied[..., 2] <= bounds[:, 1] + 1e-10)
    assert np.all(np.linalg.norm(applied[..., :2], axis=-1) <= bounds[:, 2] + 1e-10)


def test_standstill_report_requires_matching_lease_operation_and_rack_geometry():
    from rack_stop import disposition

    receipt = dict(
        outcome="confirmed",
        revokedLeases=["this-lease"],
        cancelRequestedOperations=["this-move"],
    )
    operation = dict(state="canceled", leaseId="this-lease", operationId="this-move")
    observation = dict(
        phase="settled",
        settled_position_verified=True,
        first_failure=None,
        drive_transfer="brakes-confirmed",
    )

    def decide(receipt=receipt, operation=operation, observation=observation):
        return disposition(
            "record standstill", receipt, operation, "settled", observation
        )

    assert decide() == "record standstill"
    for key in observation:
        assert (
            decide(observation={k: v for k, v in observation.items() if k != key})
            == "require reconciliation"
        )
    assert (
        decide(operation={**operation, "operationId": "other-move"})
        == "require reconciliation"
    )
    assert (
        decide(operation={**operation, "leaseId": "other-lease"})
        == "require reconciliation"
    )
    assert decide(receipt={**receipt, "outcome": "failed"}) == "require reconciliation"
    assert (
        decide(observation={**observation, "first_failure": {"time_s": 0.042}})
        == "require reconciliation"
    )
