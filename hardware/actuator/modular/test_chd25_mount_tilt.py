import numpy as np
import pytest

from chd25_mount_tilt import envelope


def test_tilt_cone_handles_interior_and_boundary_maxima_and_signed_couple():
    # Compare the support function to explicit 3D gravity directions across a cone.
    g = np.array([[[0.2, 0.1, -1.3], [0.9, -0.8, 0.1], [0, 0, 0]]])
    data = dict(
        first_moment_derivative_kg_m=g,
        tool_translation_jacobian_m=g * 0.1,
        axial_couple_gain=np.array([[1.0, -0.25, 0.0]]),
    )
    theta, az = np.meshgrid(
        np.deg2rad(np.linspace(0, 34, 92)),
        np.radians(np.arange(0, 360, 0.4)),
        indexing="ij",
    )
    directions = 9.81 * np.stack(
        (np.sin(theta) * np.cos(az), np.sin(theta) * np.sin(az), -np.cos(theta)),
        axis=-1,
    )
    brute = (
        abs(directions @ g[0].T).max(axis=(0, 1))
        + 10 * np.linalg.norm(g[0] * 0.1, axis=1)
        + 0.25 * abs(data["axial_couple_gain"][0])
    )
    np.testing.assert_allclose(
        envelope(data, 34, 10, 0.25)[0], brute, atol=0.00012, rtol=0
    )
    with pytest.raises(ValueError):
        envelope(data, -1, 10, 0.25)
