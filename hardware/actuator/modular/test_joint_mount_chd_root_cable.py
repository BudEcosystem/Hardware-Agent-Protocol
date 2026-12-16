import numpy as np
import pytest
from scipy.optimize import minimize_scalar

from joint_mount_chd_root_cable import BASE, LEADS, geometry
from joint_mount_chd_root_fixture import refine_fixture, segment_box_distance
from joint_mount_chd_middle_cable import sections
from kit import Layout, transform


@pytest.mark.parametrize("lead", LEADS)
def test_repeated_root_route_meets_both_real_grips(lead):
    angles = np.array([-24.943, 0, 30, 62.001])
    layout = Layout.read(BASE / "layout.json")
    g = geometry(np.deg2rad(angles), lead)
    curves = sections(lead, g, np.linspace(0, 1, 257))
    np.testing.assert_allclose(curves[:, :-1, -1], curves[:, 1:, 0], atol=1e-8)
    chord_len = np.linalg.norm(np.diff(curves, axis=2), axis=-1).sum(axis=(1, 2))
    np.testing.assert_allclose(chord_len, lead.length, atol=0.003, rtol=0)
    for angle, p in zip(angles, curves):
        f = layout.frames([angle, 34, -7, 12])[0]
        x = 10 * lead.lane - 25
        np.testing.assert_allclose(
            f[0] @ [*p[0, 0], 1],
            f[0] @ transform(roll_z=90) @ [x, 64, 75, 1],
            atol=1e-9,
        )
        np.testing.assert_allclose(
            f[0] @ [*p[-1, -1], 1],
            f[4] @ transform(roll_z=270) @ [x, 64, 57, 1],
            atol=1e-9,
        )


def test_piecewise_box_distance_matches_independent_scalar_minimization():
    rng = np.random.default_rng(31)
    a, b = rng.uniform(-4, 4, (2, 100, 3))
    b[:4, 1] = a[:4, 1]
    b[0] = a[0]
    half = np.array([0.7, 0.9, 1.4])
    expected = []
    for start, end in zip(a, b):

        def distance(t):
            return np.linalg.norm(np.maximum(abs(start + t * (end - start)) - half, 0))

        expected.append(
            min(
                distance(0),
                distance(1),
                minimize_scalar(
                    distance, bounds=(0, 1), method="bounded", options={"xatol": 1e-12}
                ).fun,
            )
        )
    np.testing.assert_allclose(segment_box_distance(a, b, half), expected, atol=1e-8)
    np.testing.assert_allclose(segment_box_distance(b, a, half), expected, atol=1e-8)


@pytest.mark.parametrize(
    "angle,limits", [(55.046, (0.85, 0.965)), (60.226, (-3.3, -2))]
)
def test_root_stand_refinement_preserves_clear_approach_and_refuses_insertion(
    angle, limits
):
    lead = LEADS[-1]
    stand = dict(half=[6, 6, 152.5], center=[-105, 38, 152.5], axes=np.eye(3))
    gap, _, arc = refine_fixture(lead, geometry(np.deg2rad([angle]), lead), stand, 32)
    assert arc == 2
    assert limits[0] < gap < limits[1]
