"""Floor-contact checks independent of the envelope reduction."""

import numpy as np

from joint_mount_chd_floor_support import FloorStudy, floor_maps, shifted


def test_floor_maps_reproduce_force_moment_and_diagonal_reaction_uncertainty():
    feet, B = floor_maps((0.31, 0.23))
    p = np.column_stack([feet, np.zeros(4)])
    for wrench in np.random.default_rng(41).normal(size=(32, 6)):
        load = B @ wrench
        load[:, 2] *= -1
        load[:, 2] += 12 * np.sign(feet[:, 0] * feet[:, 1])
        np.testing.assert_allclose(load.sum(0), wrench[:3], atol=1e-12)
        np.testing.assert_allclose(np.cross(p, load).sum(0), wrench[3:], atol=1e-12)


def test_sufficient_mass_carries_sampled_forces_and_yaw():
    study = FloorStudy.__new__(FloorStudy)
    study.w = np.array(
        [
            [20.0, -12.0, -60.0, 3.0, 28.0, 17.0],
            [-14.0, 22.0, -70.0, -12.0, 15.0, -27.0],
        ]
    )
    study.flange = np.array([[0.3, 0.5, 0.2], [-0.55, 0.17, 0.1]])
    study.axis = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    study.rotor = np.array([0.15, 0.12])
    study.cg_allowance = 2.2
    study.records = [dict(offset=0, model="test", phase="test")]
    study.offsets = np.array([0])
    half = [0.45, 0.32]
    root = np.array([0.15, -0.08, 0.82])
    cg = [-0.02, 0.05]
    row = study.assess(half, root, cg, 0.18, 30, 7)
    assert row["no_slip_lower_kg"] <= row["no_slip"]["min_bench_kg"]
    mass = row["no_slip"]["min_bench_kg"]
    feet, B = floor_maps(half)
    g = shifted(np.array([0.0, 0.0, -mass * 9.81, 0.0, 0.0, 0.0]), [*cg, 0])
    rng = np.random.default_rng(38)
    for i in range(2):

        def sphere(n):
            v = rng.normal(size=(128, n))
            return v / np.linalg.norm(v, axis=1)[:, None]

        f = 30 * sphere(3)
        at = (
            root + study.flange[i] + rng.uniform(0.025, 0.050, (128, 1)) * study.axis[i]
        )
        m = np.cross(at, f) + (0.004 + study.rotor[i]) * sphere(3)
        m[:, :2] += study.cg_allowance * sphere(2)
        w = shifted(study.w[i], root) + g + np.column_stack([f, m])
        r = np.einsum("fcd,nd->nfc", B, w)
        assert np.all(
            0.18 * (r[:, :, 2] - 7) >= np.linalg.norm(r[:, :, :2], axis=2) - 1e-10
        )
