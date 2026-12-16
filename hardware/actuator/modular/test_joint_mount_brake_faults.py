import numpy as np
import pytest

from joint_mount_loaded_stop import LoadedPickup
from joint_mount_motion import BUILD
from joint_mount_retention_envelope import gravity_support
from kit import Layout
from rack_stop import observable_path


def test_zero_force_wrist_couple_reaches_plant_and_requires_holding_torque():
    from power_cut import simulate

    l = Layout.read(BUILD / "layout.json")
    q = np.zeros(4)
    model = LoadedPickup(l, dict(contact_mm=50, force_n=[0, 0, 0], couple_nm=[0, 0, 0]))
    axis = model.state(q).xaxis[3]
    for sign in (1, -1):
        p = LoadedPickup(
            l, dict(contact_mm=50, force_n=[0, 0, 0], couple_nm=axis * sign * 0.2)
        )
        assert p.loaded
        np.testing.assert_allclose(
            p.held_state(q).qfrc_applied[3], sign * 0.2, atol=1e-12
        )
        a = simulate(p, q, brake_available=False, horizon_s=0.1)
        assert sign * a["final_velocity_deg_s"][3] > 0.1


@pytest.mark.parametrize("at,visible", [(0.4, True), (0.43, False), (0.668, False)])
def test_geometry_and_drive_transfer_share_readback_power_boundary(at, visible):
    failure = dict(time_s=at, reason="test", q_deg=[1, 2, 3, 4])
    raw = dict(
        pickup_stop_path=dict(first_failure=failure, valid_samples=400),
        powered_position=dict(samples=215),
        electrical_reserve=dict(readback_loss_s=0.43, witness_end_s=0.95),
        retained_drive=dict(motor_off_s=at, release_reason="supply-exhausted"),
    )
    res = observable_path(raw)
    assert res["geometry_samples"] == 215 and res["first_failure"] == (
        failure if visible else None
    )
    assert res["drive_transfer"] == ("supply-exhausted" if visible else None)
    assert raw["pickup_stop_path"]["first_failure"] is failure
    raw["electrical_reserve"].update(readback_loss_s=0.9, witness_end_s=at)
    assert observable_path(raw)["first_failure"] is failure


def test_tilt_cone_contains_independent_azimuths_and_level_case():
    c = np.array([[0, 0, 2], [1, 2, 3], [-4, 5, -0.8]])
    g = np.array([0.0, 0.0, -9.81])
    np.testing.assert_allclose(gravity_support(c, g, 0.0), abs(c @ g))
    np.testing.assert_allclose(
        gravity_support(c, g, np.pi / 2), 9.81 * np.linalg.norm(c, axis=1)
    )
    tilt = np.radians(10)
    theta, phi = np.meshgrid(np.linspace(0, tilt, 32), np.linspace(0, 2 * np.pi, 721))
    directions = np.stack(
        (np.cos(phi) * np.sin(theta), np.sin(phi) * np.sin(theta), -np.cos(theta)),
        axis=-1,
    )
    sampled = np.abs(directions @ c.T).max(axis=(0, 1)) * 9.81
    exact = gravity_support(c, g, tilt)
    assert np.all(sampled <= exact + 1e-10)
    np.testing.assert_allclose(exact, sampled, atol=0.001)


def test_drive_period_holds_torque_and_power_loss_is_asynchronous():
    from power_cut import simulate
    from twin import Twin

    twin = Twin(Layout.read(BUILD / "layout.json"))
    effort = []

    def observe(q, v, a, tau):
        effort.append(tau.copy())

    kwargs = dict(accel_deg_s2=180, power_available_s=0.013, control_period_s=0.004)
    run = simulate(
        twin,
        [0] * 4,
        [6, -10, 3, 1],
        retained_drive=kwargs,
        observe_step=observe,
        step_s=0.001,
        horizon_s=0.15,
    )
    effort = np.array(effort)
    for start in (0, 4, 8):
        np.testing.assert_array_equal(
            effort[start : start + 4], np.repeat(effort[start, None], 4, axis=0)
        )
    assert np.any(effort[12]) and np.all(effort[13:] == 0)
    assert run["retained_drive"]["motor_off_s"] == pytest.approx(0.013)
    with pytest.raises(ValueError, match="whole number"):
        simulate(
            twin,
            [0] * 4,
            retained_drive=dict(kwargs, control_period_s=0.0015),
            step_s=0.001,
            horizon_s=0.15,
        )


def test_optical_trace_requires_distinct_provider_receipts():
    from assembly_scan.scan_motion.carriage_camera_audit import inference_trace
    import uuid

    m = "claude-sonnet-5-5"
    s = dict(
        provider="claude-code",
        model=m,
        resolved_models=[m],
        result_id=str(uuid.uuid4()),
        prompt="field",
        action="hold",
        choices=["hold"],
        usage={"input_tokens": 2, "output_tokens": 1},
    )
    assert inference_trace([s], m)
    for bad in (
        [s, s],
        [dict(s, resolved_models=["other"])],
        [dict(s, action="turn")],
        [],
    ):
        assert not inference_trace(bad, m)


def test_constant_effort_delivers_the_entire_planned_stop_impulse():
    from stop_drive import RetainedDrive
    from twin import Twin

    twin = Twin(Layout.read(BUILD / "layout.json"))
    q = np.zeros(4)
    v = np.radians([0, 0, 0, 14.99027])
    with pytest.raises(ValueError, match="sampled controller"):
        RetainedDrive(twin, q, v, 180, 0.4, interval_feedforward=True)
    with pytest.raises(ValueError, match="interval feedforward"):
        RetainedDrive(
            twin, q, v, 180, 0.4, control_period_s=0.004, reaction_preview=True
        )
    from power_cut import simulate

    cfg = dict(accel_deg_s2=180, power_available_s=0.4, control_period_s=0.004)
    base = simulate(
        twin, q, np.degrees(v), step_s=0.0005, horizon_s=0.4, retained_drive=cfg
    )
    revised = simulate(
        twin,
        q,
        np.degrees(v),
        step_s=0.0005,
        horizon_s=0.4,
        retained_drive=dict(cfg, interval_feedforward=True),
    )
    assert 0.1 < revised["retained_drive"]["brake_command_s"] <= 0.112
    assert (
        base["retained_drive"]["brake_command_s"]
        > revised["retained_drive"]["brake_command_s"] + 0.02
    )


def test_elastic_prediction_preserves_anchor_slip_and_work_on_both_flanks():
    from series_brake import SeriesBrake

    b = SeriesBrake(
        axis=0,
        capacity_nm=18,
        stiffness_nm_rad=90000,
        commissioned_stiffness_nm_rad=80000,
        half_gap_rad=0.0001,
        delay_s=0,
        rise_s=0.001,
    )
    b.reaction(0.002, 0, 0)
    before = vars(b).copy()
    for angle, expected in [
        (0, 0),
        (0.0002, -8),
        (-0.0002, 8),
        (0.01, -18),
        (-0.01, 18),
    ]:
        assert b.predicted_reaction(angle) == pytest.approx(expected)
    assert vars(b) == before
