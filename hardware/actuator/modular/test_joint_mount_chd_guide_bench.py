"""Synthetic bench readings verify bounds and distinguish liner and mounting compliance."""

import pytest

from joint_mount_chd_guide_bench import COLUMNS, reduce_sweep, schedule


def campaign(k):
    for install, angle, branch, target in schedule():
        force = target + 0.03
        zero = 0.015 * install
        journal = zero + 0.06 + force / k
        liner = zero + force / 400
        yield dict(
            zip(COLUMNS, (install, angle, branch, target, force, journal, liner))
        )


@pytest.mark.parametrize("k,meets", [(100, False), (150, False), (175, True)])
def test_stiffness_bound_with_clearance(k, meets):
    result = reduce_sweep(campaign(k), 0.001, 0.05)
    assert result["tested_radial_slopes_meet_150_n_mm"] is meets
    assert result["minimum_tested_direction_stiffness_lower_bound_n_mm"] < k
    for fit in result["fits"]:
        for label, true in (
            ("journal_to_arbor_mm_n", 1 / k),
            ("liner_to_arbor_mm_n", 1 / 400),
            ("journal_to_liner_mm_n", 1 / k - 1 / 400),
        ):
            lo, hi = fit[label]
            assert lo < true < hi


def test_reversal_or_slip_conflicts_with_single_slope():
    rows = list(campaign(175))
    rows[4]["journal_minus_arbor_mm"] += 0.015
    assert not reduce_sweep(rows, 0.001, 0.05)["tested_radial_slopes_meet_150_n_mm"]


def test_one_soft_diagonal_or_incomplete_run():
    rows = list(campaign(175))
    for row in rows:
        if row["azimuth_deg"] == 45:
            row["journal_minus_arbor_mm"] += row["measured_n"] / 500
    assert not reduce_sweep(rows, 0.001, 0.05)["tested_radial_slopes_meet_150_n_mm"]
    with pytest.raises(ValueError, match="missing"):
        reduce_sweep(rows[:-1], 0.001, 0.05)
    with pytest.raises(ValueError, match="repeated"):
        reduce_sweep(rows + rows[:1], 0.001, 0.05)


def test_interpolated_weak_axis_and_incompatible_reversals():
    from joint_mount_chd_guide_tensor import fit_tensors
    from joint_mount_chd_guide_calibration import fixture_rows

    rows = list(fixture_rows((145, 300), 22.5))
    fit = reduce_sweep(rows, 0.001, 0.05)
    assert fit["tested_radial_slopes_meet_150_n_mm"]
    for tensor in fit_tensors(fit).values():
        assert tensor["resolved"] and not tensor["minimum_stiffness_meets_150"]
        lo, hi = tensor["stiffness_range_n_mm"]
        assert lo < 145 < 300 < hi
    for r in rows:
        if r["azimuth_deg"] == 180:
            r["journal_minus_arbor_mm"] += 0.003 * r["measured_n"]
    for fit in fit_tensors(reduce_sweep(rows, 0.001, 0.05)).values():
        assert not fit["resolved"]


def test_tensor_contact_matches_independent_dual_force_solution():
    import numpy as np
    from scipy.optimize import brentq
    from joint_mount_guide_contact import Guide
    from test_joint_mount_guide import one_axis

    terms = (0.006, -0.0025, 0.01)
    matrix = np.array([[terms[0], terms[1]], [terms[1], terms[2]]])
    arm = np.diag([0.1, 0.0])
    for load in (10, -10):
        for gap in (0.0, 0.04, 0.09):
            g = one_axis([0], load, Guide(compliance_yz_mm_n=terms, radial_gap_mm=gap))

            def force(t):
                return np.linalg.solve(matrix + arm + t * np.eye(2), [load * 0.1, 0])

            t = brentq(lambda t: t * np.linalg.norm(force(t)) - gap, 0, 1)
            p = force(t)
            np.testing.assert_allclose(g["radial_n"][0], -p, atol=1e-7)
            np.testing.assert_allclose(
                g["support_displacement_mm"][0], matrix @ p, atol=1e-8
            )
    free = one_axis([0], 0.15, Guide(compliance_yz_mm_n=terms))
    np.testing.assert_allclose(free["radial_n"], 0)
    with pytest.raises(ValueError, match="positive definite"):
        Guide(compliance_yz_mm_n=(0.01, 0.02, 0.01))


def test_two_land_contacts_balance_separate_forces_and_moments():
    import numpy as np
    from joint_mount_guide_contact import Guide, solve
    from pickup_dimensions import HEIGHT, RADIUS

    pose = np.eye(4)[None]
    pose[0, :3, :3] = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
    pose[0, :3, 3] = [RADIUS - 65, 0.36, HEIGHT]
    body = np.zeros((1, 6, 6))
    body[0, 1, 1] = 0.1
    body[0, 5, 5] = 0.00005
    guide = Guide(compliance_yz_mm_n=(0.01, 0, 0.008), friction=0)
    result = solve(
        pose,
        body,
        np.zeros((1, 6, 4)),
        np.zeros((1, 4)),
        np.array([1.0, 0, 0]),
        [0, 10, 0],
        0,
        guide,
        nonlinear_reference_gear=False,
    )
    # At the parallel loaded pose, the land permits 0.04 + 12*0.01 mm.
    # Independent force and moment balance: p1+p2=12; 40*p1+43.5*p2=500.
    expected = np.linalg.solve([[1, 1], [40, 43.5]], [12, 500])
    np.testing.assert_allclose(result["plane"][0], [-25, -21.5], atol=1e-7)
    np.testing.assert_allclose(
        result["contact_radial_n"][0, :, 0], -expected, atol=2e-5
    )
    np.testing.assert_allclose(result["x"][0, 1], 0.16, atol=1e-7)
    np.testing.assert_allclose(
        result["flange_wrench_n_nmm"][0], [0, -2, 0, 0, 0, 0], atol=5e-5
    )


def test_blind_cross_component_detects_skew_invisible_on_all_radial_rays():
    from joint_mount_chd_guide_calibration import fixture_rows, blind_rows
    from joint_mount_chd_guide_tensor import fit_tensors
    from joint_mount_chd_guide_holdout import evaluate

    spec = (145, 300), 22.5
    fits = fit_tensors(reduce_sweep(fixture_rows(*spec), 0.001, 0.05))
    assert evaluate(blind_rows(*spec), fits, 0.001, 0.05)["nominal_matches_all"]
    fault = evaluate(blind_rows(*spec, skew=0.0015), fits, 0.001, 0.05)
    assert all(not r["matched"] for r in fault["checks"])
