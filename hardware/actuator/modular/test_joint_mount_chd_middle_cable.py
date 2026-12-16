import numpy as np
import pytest

from joint_mount_chd_middle_cable import BASE, LEADS, geometry, sections
from joint_mount_chd_middle_pair import chord_tubes, segment_distance
from kit import Layout, transform


@pytest.mark.parametrize(
    "start,end,expected",
    [
        ([0, -1, 2], [0, 1, 2], 2),
        ([0, 1, 0], [2, 1, 0], 1),
        ([0, 0, 0], [2, 0, 0], 0),
        ([2, 0, 1], [2, 0, 3], 2**0.5),
    ],
)
def test_segments(start, end, expected):
    a, b, c, d = np.array([[-1, 0, 0], [1, 0, 0], start, end], dtype=float)
    assert segment_distance(a, b, c, d) == pytest.approx(expected)
    assert segment_distance(d, c, b, a) == pytest.approx(expected)


@pytest.mark.parametrize("lead", LEADS)
def test_free_shape_matches_both_grips_and_cut_length(lead):
    layout = Layout.read(BASE / "layout.json")
    angles = [0, 16, 36, 49.8858]
    g = geometry(np.deg2rad(angles), lead)
    curves = sections(lead, g, np.array([0, 0.5, 1]))
    np.testing.assert_allclose(curves[:, :-1, -1], curves[:, 1:, 0], atol=1e-8)
    for angle, curve in zip(angles, curves):
        frames = layout.frames([17, angle, 23, -4])[0]
        x = 10 * lead.lane - 25
        source = frames[4] @ transform(roll_z=270) @ [x, 64, 75, 1]
        target = frames[8] @ [x, 64, 57, 1]
        np.testing.assert_allclose(frames[4] @ [*curve[0, 0], 1], source, atol=1e-8)
        np.testing.assert_allclose(frames[4] @ [*curve[-1, -1], 1], target, atol=1e-8)
        a, m, b = curve.transpose(1, 0, 2)

        def norm(v):
            return np.linalg.norm(v, axis=1)

        radius = (
            norm(a - m) * norm(b - m) * norm(b - a) / (2 * norm(np.cross(a - m, b - m)))
        )
        length = 4 * radius * np.arcsin(norm(a - m) / (2 * radius))
        assert min(radius) >= 50.4 - 1e-8
        assert length.sum() == pytest.approx(lead.length)


def test_simultaneous_jackets_have_clearance_in_high_angle_bin():
    angles = np.deg2rad([49.85, 49.87, 49.8858])
    tubes = [
        chord_tubes(lead, geometry(angles, lead), slice(None), 24) for lead in LEADS
    ]
    (a, b, r), (c, d, s) = tubes
    lower = (segment_distance(a[:, None], b[:, None], c, d) - r[:, None] - s).min()
    assert 1.2 < lower < 2.14
