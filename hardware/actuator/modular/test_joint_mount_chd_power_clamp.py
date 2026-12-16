import json

import numpy as np
import pytest

from joint_mount_chd_clamped_microscope import GEOMETRY, OUT, material_properties, setup
from joint_mount_chd_clamp_verify import RouteClearance


def test_installed_mass_and_envelope():
    geometry = json.loads(GEOMETRY.read_bytes())
    m, center, tensor = material_properties(geometry["parts"])
    assert np.isclose(m, geometry["mass_kg"]) and 0.13 < m < 0.15
    assert np.all(np.linalg.eigvalsh(tensor) > 0)
    assert abs(center[0]) < 1e-8
    with np.load(OUT / "clamp-mesh.npz") as mesh:
        points = (
            np.vstack([mesh[k] for k in mesh.files if k.endswith(" vertices")]) * 0.001
        )
    assert np.all(np.abs(points - [0, 0.0565, 0.066]) <= [0.0621, 0.0206, 0.0131])
    assert geometry["shifted_control_overlap_mm3"] > 1


def test_wrong_mount_clock_rejected_before_compilation():
    mount = setup()
    mount.clocks = (0, 0, 45, 0)
    with pytest.raises(ValueError, match="quarter-turn"):
        mount.mass_scene("", None)


def test_between_pose_obstruction_is_detected():
    # Endpoints clear by 25 mm each. A hinge path crosses an obstacle halfway.
    sweep = RouteClearance.__new__(RouteClearance)
    sweep.last = np.zeros(4)
    sweep.steps = 0
    sweep.lower = 0.1
    sweep.reach = 1.0
    sweep.gap = lambda q, phase: abs(q[0] - 0.025)
    path = np.zeros((10, 4))
    path[:, 0] = np.degrees(np.linspace(0.005, 0.05, 10))
    with pytest.raises(ValueError, match="clearance"):
        sweep.observe({"phase": "synthetic obstruction"}, path)


@pytest.mark.parametrize("name", ["bridge", "post-cap", "jacket-cap", "liner"])
def test_fit_print_is_closed_oriented_and_grounded(name):
    raw = (OUT / (name + "-fit.stl")).read_bytes()
    n = int.from_bytes(raw[80:84], "little")
    facets = np.dtype(
        [("normal", "<f4", 3), ("points", "<f4", (3, 3)), ("attr", "<u2")]
    )
    assert len(raw) == 84 + 50 * n
    points = np.frombuffer(raw, dtype=facets, count=n, offset=84)["points"].astype(
        float
    )
    vertices, ids = np.unique(
        points.reshape(-1, 3).round(5), axis=0, return_inverse=True
    )
    tri = ids.reshape(-1, 3)
    directed = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    edges, counts = np.unique(np.sort(directed, axis=1), axis=0, return_counts=True)
    assert np.all(counts == 2) and np.all(edges[:, 0] != edges[:, 1])
    forward = directed[directed[:, 0] < directed[:, 1]]
    assert np.array_equal(np.unique(forward, axis=0), edges)
    a, b, c = points.transpose(1, 0, 2)
    assert np.einsum("ij,ij->", a, np.cross(b, c)) / 6 > 0
    np.testing.assert_allclose(vertices.min(0)[2], 0, atol=1e-5)
    np.testing.assert_allclose((vertices.min(0) + vertices.max(0))[:2], 0, atol=1e-4)
