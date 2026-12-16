import csv
import json

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from joint_mount_chd_roboflex_power import (
    HARNESS,
    copper_loop_per_m,
    end_temperature,
    load_case,
)


def test_room_temperature_loop_and_cabinet_balance():
    loads = [0, 1, 3, 6.7]
    lengths = {"J1": 1, "J2": 2, "J3": 3, "J4": 4}
    rows = load_case(lengths, loads, 20, 0.005)
    assert rows[0]["terminal_v"] == pytest.approx(48 - 0.107)
    assert rows[-1]["loop_ohm"] == pytest.approx(0.176)
    total = sum(
        r["terminal_v"] * i + r["interfaces_w"] + r["copper_w"]
        for r, i in zip(rows, loads, strict=True)
    )
    assert total + 0.01 * sum(loads) ** 2 == pytest.approx(48 * sum(loads))


@pytest.mark.parametrize("current", [0, 6.7, 11.3])
def test_thermal_against_numerical_integration(current):
    def derivative(_, t):
        return (current**2 * 0.039 * (1 + 0.00393 * (t - 20)) - (t - 40) / 10) / 35

    oracle = solve_ivp(derivative, (0, 600), [51], rtol=1e-10, atol=1e-10)
    assert end_temperature(51, 40, current, 600, 10, 35) == pytest.approx(
        oracle.y[0, -1]
    )


def test_archived_limits_and_voltage_sweep():
    path = HARNESS / "electrothermal"
    data = json.loads((path / "results.json").read_text())
    for amps, theta in data["max_theta_for_70c_40c_ambient_K_m_per_W"].items():
        assert end_temperature(70, 40, float(amps), 3600, theta, 10) == pytest.approx(
            70
        )
    cases = list(csv.DictReader((path / "branch-sensitivity.csv").open()))
    assert len(cases) == 108
    replay = data["hot_circuit_replay"]
    assert replay["pulse-low-return"]["peak_v"][-1] < 52
    assert replay["pulse-22u"]["peak_v"][-1] > 52 > replay["pulse-22u"]["peak_v"][0]
    for result in replay.values():
        assert result["balance_prefix_error_j"] < 0.002
        assert np.all(np.array(result["rms_branch_a"]) >= 0)
    assert copper_loop_per_m(90) == pytest.approx(0.0497289)
