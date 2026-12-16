import numpy as np
import pytest

from joint_mount_chd_subpixel_park import box, cells, fit


def expose(plane, dx, dy):
    x, y = np.floor([0.5 + dx, 0.5 + dy]).astype(int)
    u, v = 0.5 + dx - x, 0.5 + dy - y
    corners = [
        plane[3 + y + j : 51 + y + j, 3 + x + i : 51 + x + i]
        for j in range(2)
        for i in range(2)
    ]
    return (1 - v) * ((1 - u) * corners[0] + u * corners[1]) + v * (
        (1 - u) * corners[2] + u * corners[3]
    )


@pytest.mark.parametrize(
    "dx,dy", [(0.25, -0.5), (-1, 1), (-0.625, 0.375), (0.8125, -0.96875)]
)
def test_half_pixel_detector_registration(dx, dy):
    original = np.random.default_rng(253).uniform(20, 300, (54, 54))
    enrollment = expose(original, 0, 0)
    live = expose(original, dx, dy) * 1.04 - 1
    found = fit(box(live), list(cells(enrollment)))
    assert found["shift"] == [dx, dy]
    assert found["gain"] == pytest.approx(1.04)
    assert found["offset_dn"] == pytest.approx(-1.0)
    assert found["worst_quadrant_dn"] < 1e-10
