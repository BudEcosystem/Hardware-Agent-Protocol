"""Check guide equilibrium and spring force against an independent one-axis solution."""

import numpy as np
from joint_mount_guide_contact import Guide, solve
from pickup_dimensions import HEIGHT, RADIUS


def one_axis(steps, load, guide, translation=(0, 0, 0), **kwargs):
    # A decoupled translational spring gives a closed-form land-contact problem.
    # Local +Z of the tool points along world X.
    pose = np.broadcast_to(np.eye(4), (len(steps), 4, 4)).copy()
    pose[:, :3, :3] = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
    pose[:, :3, 3] = np.column_stack(
        [
            RADIUS - 60 - np.asarray(steps),
            np.zeros(len(steps)),
            np.full(len(steps), HEIGHT),
        ]
    )
    pose[:, :3, 3] += translation
    C = np.zeros((len(steps), 6, 6))
    C[:, 1, 1] = 0.1
    J = np.zeros((len(steps), 6, 4))
    return solve(
        pose,
        C,
        J,
        np.zeros((len(steps), 4)),
        np.array([1.0, 0, 0]),
        [0, load, 0],
        0,
        guide,
        **kwargs,
    )


def test_land_springs_with_gap_and_unloaded_index():
    for side in (-10, 10):
        r = one_axis([25, 0], side, Guide(stiffness_n_mm=100))
        assert not r["active"][0] and r["active"][1]
        np.testing.assert_allclose(r["radial_n"][0], 0)
        magnitude = (abs(side) * 0.1 - 0.04) / (0.1 + 0.01)
        np.testing.assert_allclose(
            r["radial_n"][1], [-np.sign(side) * magnitude, 0], atol=1e-7
        )
        np.testing.assert_allclose(
            r["lateral_mm"][1], 0.04 + magnitude / 100, atol=1e-8
        )
        assert r["axial_n"][1] < 0


def test_free_journal_and_turning_drag():
    r = one_axis([0], 0.2, Guide(), slide=0, spin=1)
    np.testing.assert_allclose(r["radial_n"], 0)
    a = one_axis([0], 10, Guide(), slide=0, spin=1)
    b = one_axis([0], 10, Guide(), slide=0, spin=-1)
    np.testing.assert_allclose(a["radial_n"], b["radial_n"])
    np.testing.assert_allclose(a["drag_nmm"], -b["drag_nmm"])
    assert a["drag_nmm"][0] < 0 and abs(a["axial_n"][0]) < 1e-10


def test_chamfer_captures_before_arbor():
    stroke = np.arange(25, -0.1, -0.25)
    a = one_axis(stroke, 10, Guide())
    assert min(a["free_capture_margin_mm"]) > 0
    assert np.all(a["lateral_mm"][a["nose"] >= -20] < 0.25)
    assert max(abs(a["axial_n"])) > abs(a["axial_n"][-1])


def test_missed_inlet_can_be_screened_without_solving_beyond_it():
    from joint_mount_guide_contact import inlet_samples
    from pickup_guide_geometry import ENTRY

    free = one_axis([25, 0], 100, Guide(), free_only=True)
    assert set(free) == {"free_nose_mm", "free_capture_margin_mm"}
    assert np.all(free["free_capture_margin_mm"] < 0)
    assert free["free_nose_mm"][0] < ENTRY < free["free_nose_mm"][1]
    np.testing.assert_array_equal(inlet_samples(free["free_nose_mm"]), [True, True])


def test_translating_a_station_preserves_loaded_contact_and_capture():
    shift = np.array([-450.0, 80.0, 564.0])
    stroke = np.arange(25, -0.1, -0.5)
    guide = Guide(compliance_yz_mm_n=(1 / 150, 0, 1 / 150))
    stock = one_axis(stroke, 10, guide)
    moved = one_axis(stroke, 10, guide, translation=shift,
                     station_origin_mm=shift + [RADIUS, 0, HEIGHT])
    for field in ("radial_n", "lateral_mm", "free_capture_margin_mm", "nose"):
        np.testing.assert_allclose(moved[field], stock[field], atol=1e-8)
