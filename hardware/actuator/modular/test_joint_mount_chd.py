"""Independent lever and coordinate checks for candidate joint compliance."""

import numpy as np
from kit import transform
from joint_mount_chd_precision import project
from joint_mount_chd_capture import propagate


def test_rotor_compliance_matches_a_loaded_lever():
    # The equivalent rotational spring is 10 N m/rad. A 1 N side force at
    # 100 mm produces .01 rad and a 1 mm displacement in the load direction.
    C = np.zeros((6, 6))
    C[5, 5] = 1e-4
    local = transform()
    load = np.array([0.0, 1.0, 0.0])
    tip = np.array([100.0, 0.0, 0.0])
    np.testing.assert_allclose(project(local, tip, C) @ load, [0, 1, 0], atol=1e-12)
    wrench = np.r_[load, [0.0, 0.0, 0.0]]
    np.testing.assert_allclose(
        propagate(local, tip, C) @ wrench, [0, 1, 0, 0, 0, 0.01], atol=1e-12
    )


def test_adapter_projection_is_invariant_to_changing_world_frame():
    datum = transform(x=81, y=-33, z=50, pitch=45, roll_z=36)
    world = transform(x=-90, y=63, z=-20, pitch=-39, roll_z=74)
    point = np.array([86.0, 10.0, 87.0])
    C = np.diag([0.01, 0.03, 0.04, 1e-5, 2e-5, 3e-5])
    new = world[:3, :3] @ point + world[:3, 3]
    A = project(datum, point, C)
    B = project(world @ datum, new, C)
    np.testing.assert_allclose(B, world[:3, :3] @ A @ world[:3, :3].T, atol=1e-12)
    np.testing.assert_allclose(A, propagate(datum, point, C)[:3, :3], atol=1e-12)


def test_candidate_scenario_matches_independent_single_pose_compliance():
    import json
    from joint_mount_chd_capture import response
    from joint_mount_chd_trial import candidate_chain
    from joint_mount_chd_layout import CandidateLayout, OUT
    from joint_mount_chd_precision import matrix
    from kit import ROOT

    parts = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}
    passive = json.loads((ROOT / "generated/stiffness.json").read_bytes())["parts"]
    parts.update({name: np.array(v[-1]["compliance"]) for name, v in passive.items()})
    poses = np.deg2rad([[0, 0, 0, 0], [22, -31, 9, 51], [-40, 17, 20, -35]])
    builds = []
    for stiffness in (5000, 13000):
        layout = CandidateLayout.read(OUT / f"simulation/{stiffness}/layout.json")
        tips, tensors, axes = candidate_chain(layout, poses, parts)
        for i, pose in enumerate(poses):
            tip, elastic, gear, tilt, jacobian = response(layout, pose, parts)
            expected = elastic + gear / (1000 * stiffness) + tilt / 100_000_000
            np.testing.assert_allclose(tips[i], tip, atol=1e-10)
            np.testing.assert_allclose(tensors[i], expected, atol=1e-11)
            np.testing.assert_allclose(axes[i], jacobian, atol=1e-10)
        builds.append(layout)
    assert builds[0].identity != builds[1].identity
    for side in ("fixed", "moving"):
        assert builds[0].mount_properties[side] == builds[1].mount_properties[side]


def test_service_epochs_resolve_their_own_registered_scanner_program():
    import json
    import pytest
    from assembly_scan.scan_motion.reader import load_program
    from joint_mount_chd_layout import CandidateLayout, OUT, digest

    sim = OUT / "simulation"
    identity = CandidateLayout.read(sim / "13000/layout.json").identity
    old = sim / "previous-service/scanner-program.json"
    new = sim / "commissioning/scanner-program.json"
    assert digest(old) != digest(new)
    for path in (old, new):
        routed, recorded = load_program("pickup-rack-wrist", identity, digest(path))
        assert recorded == digest(path)
        assert routed == json.loads(path.read_bytes())
    with pytest.raises(ValueError, match="differs from enrolled assembly"):
        load_program("pickup-rack-wrist", identity, "0" * 64)


def test_sampled_watchdog_expires_stale_motion_and_accepts_timely_renewal():
    from joint_mount_chd_stop_feedback import command_clock

    stale = command_clock(601, 20, {4: 0, 8: 0, 12: 0, 16: 0, 20: 1})
    assert stale["time_ms"] == 20 and stale["cause"] == "local command expired"
    assert all(not row["accepted"] for row in stale["events"])
    renewed = command_clock(601, 20, {16: 1, 20: 0, 32: 1})
    assert renewed["time_ms"] == 36
    assert [r["accepted"] for r in renewed["events"]] == [True, False, False]
    assert command_clock(21, None, {})["time_ms"] == 24
    assert command_clock(19, 20, {})["cause"] == "stop received"


def test_delayed_stop_matches_integrated_velocity_and_rate():
    from joint_mount_chd_engaged_stop import delayed_stop
    from twin import DT

    q = np.array([0.15, -0.2])
    v = np.deg2rad([15.0, -9.0])
    pos, speed, acceleration = delayed_stop(q, v, 20, 180)
    np.testing.assert_allclose(
        pos[1:] - pos[:-1], (speed[1:] + speed[:-1]) * DT / 2, atol=1e-13
    )
    np.testing.assert_allclose(
        np.diff(speed, axis=0), acceleration[:-1] * DT, atol=1e-13
    )
    np.testing.assert_allclose(pos[10], q + 0.020 * v)
    np.testing.assert_allclose(speed[-1], 0, atol=1e-13)
    assert np.rad2deg(abs(acceleration).max()) <= 180


def test_foundation_reactions_recover_closed_form_cardinal_bolt_group():
    from joint_mount_chd_foundation_loads import solve_group

    pattern = np.array([[0.05, 0], [0, 0.05], [-0.05, 0], [0, -0.05]])
    # The gravity moment unloads one position by 20/(2*0.05) N. The
    # 0.1 m tool height couples a horizontal force into the same pair.
    result = solve_group(
        pattern, np.array([0, 0, 0.1]), 100.0, np.array([0, 20.0, 0]), 3.0
    )
    variable = 10 * np.hypot(0.25, 0.1 / (2 * 0.05))
    np.testing.assert_allclose(result["uplift_n"], -25 + 200 + variable + 30)
    np.testing.assert_allclose(result["compression_n"], 25 + 200 + variable + 30)
    np.testing.assert_allclose(result["shear_n"], 2.5)
    assert result["uplift_index"] == 2
    # At x=0.1 the y-directed tool force generates 1 N m of torsion.
    eccentric = solve_group(pattern, np.array([0.1, 0, 0]), 0.0, np.zeros(3), 0.0)
    np.testing.assert_allclose(eccentric["shear_n"], 2.5 + 1 / (4 * 0.05))


def test_foundation_momentum_check_preserves_fixed_root_reaction():
    from joint_mount_chd_foundation_dynamics import RootDynamics
    from joint_mount_chd_layout import CandidateLayout, OUT

    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    model = RootDynamics(layout)
    q = np.array([0.4, -0.5, 0.03, 0.1])
    v = np.array([0.1, -0.1, 0.14, 0])
    a = v * 2
    before = model.sample(q, v, a)[0]
    assert max(model.check(q, v, a)) < 1e-6
    np.testing.assert_array_equal(model.sample(q, v, a)[0], before)
    np.testing.assert_allclose(
        model.sample(q, v * 0, a * 0)[0], model.sample(q, v, a)[1], atol=1e-9
    )


def test_foundation_root_torque_becomes_tangential_bolt_force():
    from joint_mount_chd_foundation_dynamics import reactions

    xy = np.array([[0.1, 0], [0, 0.1], [-0.1, 0], [0, -0.1]])
    # A +Y force at z=+0.2 m generates -2 N m of roll at the mounting plane.
    # Yaw torque adds another 10 N of +Y shear at the +X bolt.
    w = np.array([[0, 10.0, -40.0, -2.0, 0.0, 4.0]])
    axial, shear = reactions((xy, 0, np.zeros(6)), w)
    np.testing.assert_allclose(axial[0], [-10, -20, -10, 0], atol=1e-12)
    np.testing.assert_allclose(
        shear[0], [12.5, np.hypot(10, 2.5), 7.5, np.hypot(10, 2.5)]
    )


def test_coupled_frame_grip_interval_contains_limiting_horizontal_load():
    from joint_mount_chd_foundation_grip import demand

    xy = np.array([[0.05, 0.05], [-0.05, 0.05], [-0.05, -0.05], [0.05, -0.05]])
    # The hypothetic applied force acts at the bolt-group center (work axis
    # along +Z). Compare to a dense independent sweep of force directions.
    p = np.array([[0.0, 0.0, -0.05]])
    axis = np.array([[0.0, 0.0, 1.0]])
    w = np.array([[3.0, -2.0, -12.0, 0.5, 0.3, 0.8]])
    r = demand(xy, (0, np.zeros(6)), w, p, axis, 0, 0.0, 0.2)
    from joint_mount_chd_foundation_dynamics import reactions

    rng = np.random.default_rng(981)
    v = rng.normal(size=(2000, 3))
    force = 10 * v / np.linalg.norm(v, axis=1)[:, None]
    for h in (0.025, 0.05):
        wrench = w + np.column_stack((force, np.cross(p + h * axis, force)))
        axial, shear = reactions((xy, 0, np.zeros(6)), wrench)
        assert (axial[:, 0] + shear[:, 0] / 0.2).max() <= r["upper_n"]
    assert r["lower_n"] <= r["upper_n"] < r["lower_n"] + 0.12


def test_clamp_preload_lower_bound_with_uplift_compression_and_adc_error():
    from joint_mount_chd_foundation_live import lower_preload

    preload = np.array([390.0, 500.0, 455.0, 480.0])
    nominal = np.array([196.0, -188.0, 86.0, -298.0])
    for factor in (0.2, 0.3):
        for err in (-13.0, 13.0):
            tension = preload + factor * (nominal + err)
            for gain in (0.995, 1.005):
                for offset in (-1.0, 1.0):
                    counts = np.rint(2048 + 2 * (tension * gain + offset))
                    assert np.all(
                        lower_preload(counts, nominal, 13.0) <= preload + 1e-9
                    )


def test_relay_heartbeat_cannot_extend_source_command_lifetime():
    from joint_mount_chd_stop_feedback import command_clock

    frames = {3: 1, 7: 2, 11: 3, 15: 4, 19: 5, 23: 6}
    baseline = command_clock(60, 20, frames)
    assert baseline["time_ms"] == 44
    bounded = command_clock(60, 20, frames, origin_ms=dict.fromkeys(frames, 0))
    assert bounded["time_ms"] == 20
    assert [r["clock_ms"] for r in bounded["events"]] == [4, 8, 12, 16]
    assert all(
        r["accepted"] and r["retained_deadline_ms"] == 20 for r in bounded["events"]
    )
    # A fresh source may renew the horizon. Missing origin and future times outside
    # the clock bound cannot. The uncertainty is subtracted at the receiver.
    mixed = command_clock(
        80,
        20,
        {3: 1, 6: 2, 7: 3, 10: 4},
        origin_ms={3: 0, 6: 6, 10: 13},
        clock_error_ms=2,
    )
    assert [r["accepted"] for r in mixed["events"]] == [True, True, False, False]
    assert mixed["time_ms"] == 24
