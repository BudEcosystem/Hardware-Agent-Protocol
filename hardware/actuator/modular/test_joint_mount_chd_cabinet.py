"""Fixed cable endpoints, bend recovery, compliance and routing allowance."""

import numpy as np
import pytest

from joint_mount_chd_cabinet import CABINET_ALLOWANCE, LANES, route
from joint_mount_chd_cabinet_guide import FIRST, route as supported
from joint_mount_chd_cabinet_elastic import integral, mesh, solve


@pytest.mark.parametrize("path,internal", [(route, 178.555), (supported, 177.826)])
def test_panel_and_grips(path, internal):
    for y in LANES:
        edges = path(y)
        np.testing.assert_allclose(edges[0].start, [-64, y, 57])
        np.testing.assert_allclose(edges[-1].at(1), [-342, y, 66])
        for left, right in zip(edges, edges[1:]):
            np.testing.assert_allclose(left.at(1), right.start)
            np.testing.assert_allclose(left.end_tangent(), right.tangent, atol=1e-12)
        lengths = [
            np.linalg.norm(np.diff(e.at(np.linspace(0, 1, 1025)), axis=0), axis=1).sum()
            for e in edges
        ]
        assert CABINET_ALLOWANCE - sum(lengths) == pytest.approx(internal, abs=0.001)


@pytest.mark.parametrize("path", [route, supported])
def test_rod_mesh_reproduces_analytic_datums(path):
    ds, theta, points = mesh(80, path)
    np.testing.assert_allclose(
        integral(ds, theta)[0], np.diff(points, axis=0), atol=1e-14
    )


def test_stress_free_formed_cable():
    row, pts, design = solve(40, 0.005, True, True, gravity=0, path=supported)
    np.testing.assert_allclose(pts, design, atol=1e-10)
    assert row["min_bend_radius_mm"] == pytest.approx(FIRST)
    assert row["min_table_gap_mm"] == pytest.approx(2.35)


def test_relaxation_reverses_clearance_decision():
    row, pts, _ = solve(80, 0.001, True, True, path=supported, free_delta_mm=-1)
    assert row["end_error_mm"] < 1e-5
    assert row["min_bend_radius_mm"] >= FIRST - 1e-8
    # A point on the rod near the stand's top corner lies inside a jacket radius.
    # Segment sag on this refined mesh is under 0.05 mm.
    samples = (
        (1 - np.linspace(0, 1, 101)[:, None, None]) * pts[:-1]
        + np.linspace(0, 1, 101)[:, None, None] * pts[1:]
    ) * 1000
    lower, upper = np.array([199, 0]), np.array([211, 41])
    separation = np.maximum(np.maximum(lower - samples, samples - upper), 0)
    assert np.linalg.norm(separation, axis=2).min() + 0.05 < 3.15


def test_shortened_span_fails_geometric_closure():
    with pytest.raises(ValueError, match="shorter than"):
        solve(40, 0.005, False, True, path=supported, free_delta_mm=-50)
