import json
import numpy as np
import pytest
from joint_mount_chd25_layout import OUT, Fitted25
from joint_mount_chd25_mcp import FittedPlant
from kit import Layout, ROOT
from twin import Twin


def test_holding_reserve_follows_the_specific_simulated_drive():
    original = Twin(
        Layout.read(ROOT / "layouts/six-axis.json"), holding_force_radius_n=10
    )
    fitted = FittedPlant(Fitted25.read(OUT / "six-axis.json"))
    assert original.layout.identity != fitted.layout.identity
    for model, limit in ((original, 14.0), (fitted, 63.0)):
        assert np.all(model.model.actuator_ctrlrange[:, 1] == 2 * limit)
        model.check_holding_demands(np.full(6, limit))
        with pytest.raises(ValueError, match="static holding demand"):
            model.check_holding_demands(np.full(6, limit + 1e-5))


def test_loaded_force_is_enclosed_once():
    model = FittedPlant(Fitted25.read(OUT / "six-axis.json"))
    d = model.state([6, -7, 10, 8, -9, 15])
    actual = model.applied_tool_torque(d)
    sphere = model.holding_demands(d, 0)
    assert np.all(np.abs(d.qfrc_bias - actual) <= sphere + 1e-12)
    for sign in [-1.0, 1.0]:
        model.tool_force_n = sign * np.array([0.0, 10.0, 0.0])
        np.testing.assert_allclose(model.holding_demands(d, 0), sphere, atol=1e-10)
        assert np.all(
            np.abs(d.qfrc_bias - model.applied_tool_torque(d)) <= sphere + 1e-12
        )


def test_published_stop_traces_reach_zero_speed_inside_angular_travel():
    for name in ("loads.json", "loads-150.json"):
        report = json.loads((OUT / name).read_bytes())
        case = report["achieved_on_sample"]["any_powered_stop"]
        dt = case["stop_trace"][-1]["t"]
        v = np.asarray(case["speed_rad_s"])
        acc = np.asarray(case["accel_rad_s2"])
        np.testing.assert_allclose(v + acc * dt, np.zeros(6), atol=1e-12)
        final = np.asarray(case["pose_deg"]) + np.degrees(v * dt + 0.5 * acc * dt**2)
        from kit import LIMIT_DEG

        assert max(abs(final)) <= LIMIT_DEG
        assert min(x["gap_mm"] for x in case["stop_trace"]) >= 3
