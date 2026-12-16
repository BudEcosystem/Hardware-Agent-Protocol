import numpy as np
import pytest
from rack_power import Supply, evaluate


def budget(
    supply=Supply(),
    *,
    off=0.2,
    close=0.1,
    end=0.4,
    reason="brakes-confirmed",
    speed=0.0
):
    torque = np.full((round(end / 0.002), 4), 1.0)
    return evaluate(
        supply,
        {
            "retained_drive": dict(
                motor_off_s=off, brake_command_s=close, release_reason=reason
            )
        },
        torque,
        torque * speed,
        0.002,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"motor_j": None},
        {"motor_j": [1, 2, 3, True]},
        {"motor_j": [1, 2, 3, float("nan")]},
        {"ready": 1},
    ],
)
def test_invalid_profile(kwargs):
    with pytest.raises(ValueError):
        Supply(**kwargs)


def test_zero_and_late_drop():
    immediate = budget(Supply(motor_j=[20, 0, 20, 20]))
    assert (
        immediate["supply_dropout_s"] == 0
        and immediate["first_failure"]["reason"] == "J2 motor reserve"
    )
    late = budget(Supply(monitor_window_s=0.25))
    assert (
        late["supply_dropout_s"] is None
        and late["active_through_transfer"]
        and not late["verified"]
    )


def test_regeneration_and_exact_energy():
    absorbed = budget(speed=-3)
    np.testing.assert_allclose(absorbed["shaft_absorbed_j"], [0.6] * 4)
    assert absorbed["required_motor_j"] == budget()["required_motor_j"]
    assert not budget(Supply(motor_j=absorbed["required_motor_j"]))["verified"]


def test_separate_rails():
    assert (
        budget(Supply(regulated=False))["first_failure"]["reason"]
        == "brake release voltage"
    )
    assert (
        budget(Supply(common_ohm=0.12))["first_failure"]["reason"] == "X2 undervoltage"
    )


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        (
            dict(off=None, close=None, end=0.20, reason=None),
            "brake transfer unconfirmed",
        ),
        (
            dict(off=0.2, close=0.1, reason="supply-exhausted"),
            "brake transfer unconfirmed",
        ),
        (dict(end=0.25), "witness trace truncated"),
    ],
)
def test_incomplete_reference_stays_unverified(kw, reason):
    b = budget(**kw)
    assert b["first_failure"]["reason"] == reason and not b["verified"]
    assert b["supply_dropout_s"] is None


def test_invalid_trace():
    with pytest.raises(ValueError):
        budget(off=0.6)


def test_pose_reporting_stops_at_readback_loss_and_needs_full_rest_interval():
    from rack_stop import powered_position

    samples = [([k] * 4, [0.0] * 4) for k in range(401)]
    rail = {"witness_end_s": 0.306, "readback_loss_s": 0.240}
    observed = powered_position(samples, 0.002, rail)
    assert observed["last_deg"] == [119] * 4 and not observed["rest_observed"]
    assert (
        powered_position(samples, 0.002, dict(rail, readback_loss_s=0))["samples"] == 0
    )
    healthy = dict(rail, readback_loss_s=0.430)
    assert powered_position(samples, 0.002, healthy)["rest_observed"]
    samples[125] = (samples[125][0], [0.101, 0, 0, 0])
    assert not powered_position(samples, 0.002, healthy)["rest_observed"]
