import numpy as np
import pytest

from assembly_scan.scan_motion.carriage_portal import (
    E,
    OUT,
    Section,
    displacement,
    estimate,
    read,
)
from assembly_scan.scan_motion.carriage_portal_fem import grillage
from assembly_scan.scan_motion.carriage_portal_material import parts
from assembly_scan.scan_motion.carriage_portal_clearance import separation
from assembly_scan.scan_motion.carriage_route import duration


def test_midspan_point_and_uniform_beam_limits():
    s = Section(0.16, 0.85, 0.006)
    length = 2.98
    load = 1300
    point = displacement(
        length, np.array([0, length / 2, length]), length / 2, load, 0, s
    )
    assert point == pytest.approx([0, load * length**3 / (48 * E * s.inertia), 0])
    uniform = displacement(length, np.array([length / 2]), length / 2, 0, 300, s)
    assert uniform[0] == pytest.approx(5 * 300 * length**4 / (384 * E * s.inertia))


@pytest.mark.parametrize("midposts", [True, False])
def test_eccentric_load_and_post_compatibility_against_finite_elements(midposts):
    cfg = read(OUT / "design.json")
    cfg["midposts"] = midposts
    row = dict(
        xyz=[0.3, -0.36, 1.32],
        eye_m=[0.2, -0.6, 0.4],
        arm_mass_kg=43.2,
        quill_mass_kg=98.0,
        arm_cg_offset_xy_m=[0.125, -0.15],
        quill_rotation_rad=[0, 0, 0],
        quill_shift_m=[0, 0, 0],
    )
    a = estimate(
        [row], Section(**cfg["bridge"]), Section(**cfg["runway"]), midposts=midposts
    )
    f = grillage(row, cfg)
    for field in ("slope_x", "slope_y", "drop_m"):
        assert f[field] == pytest.approx(a[field][0], abs=1e-10)
    assert f["mode_hz"] > 0


def test_moving_carriage_does_not_hide_relative_runway_motion():
    records = parts(read(OUT / "design.json"))
    left = next(p for p in records if p["name"] == "Post 1.2")
    box = dict(left, group="trolley", center_mm=[0, 0, 0])
    assert separation(
        left, box, np.array([-500, -100, 0]), np.array([400, 100, 0])
    ) == pytest.approx(420)
    assert (
        separation(left, box, np.array([-1040, -100, 0]), np.array([400, 100, 0])) == 0
    )


def test_derating_vertical_acceleration_preserves_horizontal_moves():
    xy = np.r_[0.02, 0.02, 0, np.zeros(8)]
    z = np.r_[0, 0, 0.02, np.zeros(8)]
    assert duration(xy, 0.35) == duration(xy, 0.6)
    assert duration(z, 0.35) > duration(z, 0.6)
