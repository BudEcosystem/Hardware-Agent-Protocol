import json

import mujoco
import numpy as np
import pytest

from joint_mount_chd_harness_loads import (
    CASES,
    DEST,
    FIELD,
    LAYOUT,
    CandidateLayout,
    coefficients,
    gravity_trace,
    home_load,
    plant_for,
    registered_response,
    routes,
    spans,
)


@pytest.fixture(scope="module")
def kit_data():
    return CandidateLayout.read(LAYOUT), routes(json.loads(LAYOUT.read_bytes()))


def test_supported_lengths_and_allowance(kit_data):
    layout, branches = kit_data
    for b in branches:
        sections = list(spans(layout, b, 0.055))
        assert sum(s[1] for s in sections) == pytest.approx(b.one_way_m - 0.5)
        assert sections[-1][2] == [0, 0.055, 0.066]
    mass = {
        name: plant_for(*kit_data, *CASES[name]).model.body_mass.sum()
        for name in ("original", "extra", "substitution")
    }
    assert mass["substitution"] == pytest.approx(mass["original"], abs=1e-10)
    assert mass["extra"] - mass["original"] == pytest.approx(
        0.060 * sum(b.one_way_m - 0.5 for b in branches)
    )
    with pytest.raises(ValueError, match="exceeds"):
        plant_for(*kit_data, 1.5, 0.055, True)


def test_replayed_torque_and_calibration(kit_data):
    plant = plant_for(*kit_data, *CASES["extra"])
    poses = np.vstack(
        [np.zeros(4), np.random.default_rng(1406).uniform(-1, 1, (35, 4))]
    )
    trace = gravity_trace(coefficients(plant, 50), poses)
    data = mujoco.MjData(plant.model)
    for q, torque in zip(poses, trace):
        data.qpos[:] = q
        mujoco.mj_forward(plant.model, data)
        np.testing.assert_allclose(torque, data.qfrc_bias, atol=1e-12)
    spec = kit_data[0].mount_properties["simulated_motor"]
    pos, _ = registered_response(plant, poses, 0.05, spec)
    np.testing.assert_array_equal(pos[0], np.zeros(6))
    assert home_load(plant, 4.81) > 14
    np.testing.assert_array_equal(plant.model.opt.gravity, FIELD)
    assert home_load(plant_for(*kit_data, *CASES["original"]), 4.81) < 14


def test_archived_envelope_and_pose_sensitivity():
    result = json.loads((DEST / "loads.json").read_bytes())
    cases = result["cases"]
    assert result["static_targets"] == 155
    assert sum(result["ticks"].values()) == 273468
    assert cases["original"]["all_pose_cone_deg"] == pytest.approx(4.83632, abs=1e-5)
    assert (
        cases["extra"]["all_pose_cone_deg"]
        < 4.81
        < cases["substitution"]["all_pose_cone_deg"]
    )
    assert cases["extra"]["depth_50_max_delta_position_mm"] > 0
    assert (
        cases["substitution"]["depth_50_max_delta_position_mm"]
        > cases["extra"]["depth_50_max_delta_position_mm"]
    )
    for case in cases.values():
        assert case["native_max_error_nm"] < 1e-10


def test_live_boundary_and_recovery_receipts():
    from joint_mount_chd_harness_trial import WiredLayout
    from ollama_decision import receipt

    old, wired = [
        json.loads((DEST / f"home-{name}.json").read_bytes())
        for name in ("original", "extra")
    ]
    assert old["assembly"] == CandidateLayout.read(LAYOUT).identity
    assert wired["assembly"] == WiredLayout.read(LAYOUT).identity != old["assembly"]
    assert (
        old["operation"]["state"] == "completed"
        and max(old["peak_holding"]["value"]) < 14
    )
    assert (
        wired["operation"]["state"] == "failed"
        and wired["operation"]["effect"] == "none"
    )
    assert wired["start"]["value"] == wired["after"]["value"]
    assert not wired["operation"]["error"]["mayHaveActed"]
    assert wired["predicted_home_nm"][0] == pytest.approx(
        json.loads((DEST / "loads.json").read_bytes())["cases"]["extra"][
            "home_root_at_4p81deg_nm"
        ]
    )
    assert len(wired["inference"]) == 1
    turn = wired["inference"][0]
    assert receipt(turn["reply"])["result_id"] == turn["result_id"]
    assert wired["choice"] == min(
        wired["endpoint_maximum_nm"], key=wired["endpoint_maximum_nm"].get
    )
    assert (
        wired["recovery_operation"]["state"] == "completed"
        and wired["recovery_operation"]["leaseId"]
    )
    np.testing.assert_allclose(
        wired["final"]["value"],
        wired["recovery_positions_deg"][wired["choice"]],
        atol=0.01,
    )
