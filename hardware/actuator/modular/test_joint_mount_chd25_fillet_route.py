"""Check the route solver, CAD lengths and native broad-phase comparison."""

from itertools import combinations
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_fillet_fit import native, matrix
from joint_mount_chd25_fillet_route import full_curve, rounded
from joint_mount_chd_middle_pair import segment_distance


def test_native_tree_agrees_with_exhaustive_segments():
    random = np.random.default_rng(431)
    paths = np.cumsum(random.normal(size=(9, 27, 3)), axis=1)
    paths += random.uniform(-8, 8, size=(9, 1, 3))
    with TemporaryDirectory() as tmp:
        d = matrix(native(tmp), paths, np.arange(len(paths), dtype=np.int32), 9.0)
    for i, j in combinations(range(len(paths)), 2):
        a, b = paths[i], paths[j]
        exact = segment_distance(
            a[:-1, None], a[1:, None], b[None, :-1], b[None, 1:]
        ).min()
        np.testing.assert_allclose(d[i, j], min(exact, 9.0), atol=2e-10)


def test_three_fillet_length_and_port_arcs():
    degrees = np.linspace(-65, 65, 27)
    design = [
        462,
        154.50523442741888,
        57.494008831340636,
        107.13058477406125,
        -44.3511314200361,
    ]
    path, _, vertices = full_curve(5, 6, (1, 3), degrees, design, 120)
    length, flat, *_ = rounded(vertices)
    assert flat.min() > 0
    np.testing.assert_allclose(length, 462, atol=1e-5)
    polygon = np.linalg.norm(np.diff(path, axis=1), axis=2).sum(1)
    assert np.max(abs(polygon - (462 + 48 * np.pi))) < 0.01


def test_native_degenerate_and_crossing():
    paths = np.array(
        [
            [[0, 0, 0], [2, 0, 0]],
            [[1, -1, 0], [1, 1, 0]],
            [[0, 2, 0], [2, 2, 0]],
            [[3, 0, 0], [3, 0, 0]],
        ],
        dtype=float,
    )
    with TemporaryDirectory() as tmp:
        d = matrix(native(tmp), paths, np.arange(len(paths), dtype=np.int32), 10.0)
    np.testing.assert_allclose(d[0, 1:], [0, 2, 1], atol=1e-12)
