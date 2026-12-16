"""Check off-grid torque coverage and bind the installed-base trials to their model."""

import json

import numpy as np
import pytest

from joint_mount_chd_mount_cone import (
    DEST,
    LAYOUT,
    CandidateLayout,
    continuous_upper,
    digest,
)
from ollama_decision import receipt


def test_off_grid_maximum_has_interpolation_allowance():
    # The unique maximum occurs at 4 degrees in each of three joints.
    # A grid with only -65, 0, +65 as vertices misses that value.
    phase = np.radians(4)
    weights = np.array([0, np.cos(phase), np.sin(phase)])
    coeff = np.zeros((3, 3, 3, 4, 6))
    coeff[..., 0, 2] = np.einsum("i,j,k->ijk", weights, weights, weights)
    for segments in (2, 26):
        upper, allowance = continuous_upper(coeff, segments)
        grid_peak = upper[0, 0] - allowance[0, 0]
        assert grid_peak < 1 <= upper[0, 0]
    assert upper[0, 0] < 1.01


@pytest.mark.parametrize(
    "plane,file,folder,angles",
    [
        (25, "bounds.json", "proximal-trial", (5, 6)),
        (50, "distal-bounds.json", "distal-trial", (4, 5)),
    ],
)
def test_home_witness_and_generic_bridge_receipts(plane, file, folder, angles):
    bounds = json.loads((DEST / file).read_bytes())
    assert bounds["force_contact_mm"] == plane
    assert bounds["layout_sha256"] == digest(LAYOUT)
    assert bounds["assembly"] == CandidateLayout.read(LAYOUT).identity
    for r in bounds["thresholds"]:
        assert (
            r["home_limiting_joint"] == 1 and r["overload_witness_nm"] > r["limit_nm"]
        )
        assert (
            r["all_poses_through_deg"]
            < r["home_crossing_deg"]
            < r["overload_witness_deg"]
        )
    trials = [
        json.loads((DEST / f"{folder}/inclination-{i}.json").read_bytes())
        for i in angles
    ]
    ok, hold = trials
    assert all(
        r["force_contact_mm"] == plane
        and r["assembly"] == bounds["assembly"]
        and r["operation"]["leaseId"]
        for r in trials
    )
    assert (
        ok["operation"]["state"] == "completed"
        and max(ok["peak_holding"]["value"]) < 14
    )
    assert (
        hold["operation"]["state"] == "failed"
        and not hold["operation"]["error"]["mayHaveActed"]
    )
    assert hold["start"]["value"] == hold["after"]["value"]
    assert all(
        receipt(t["reply"])["result_id"] == t["result_id"] for t in hold["inference"]
    )
    key = hold["choice"]
    assert key == min(hold["endpoint_maximum_nm"], key=hold["endpoint_maximum_nm"].get)
    np.testing.assert_allclose(
        hold["final"]["value"], hold["recovery_positions_deg"][key], atol=0.01
    )
    assert (
        hold["recovery_operation"]["state"] == "completed"
        and max(hold["peak_holding"]["value"]) < 14
    )


def test_uncertainty_and_intermediate_contact():
    import mujoco
    from joint_mount_chd_mount_cone import installation_screen
    from twin import Twin

    safe = installation_screen(4.5, 0.2, 10)
    review = installation_screen(4.5, 0.5, 10)
    assert safe["whole_range_inside_static_holding_limit"]
    assert not review["whole_range_inside_static_holding_limit"]
    for invalid in ((-1, 0, 10), (0, float("nan"), 10), (0, 0, 11), (88, 5, 0)):
        with pytest.raises(ValueError):
            installation_screen(*invalid)
    rng = np.random.default_rng(3111)
    plant = Twin(CandidateLayout.read(LAYOUT))
    for _ in range(96):
        theta = np.deg2rad(rng.uniform(0, 4.7))
        phi = rng.uniform(0, 2 * np.pi)
        plant.model.opt.gravity[:] = -9.81 * np.array(
            [np.sin(theta) * np.cos(phi), np.sin(theta) * np.sin(phi), np.cos(theta)]
        )
        d = plant.state(rng.uniform(-65, 65, 4))
        tcp = d.site("tcp")
        point = tcp.xpos + rng.uniform(0.025, 0.05) * tcp.xmat.reshape(3, 3)[:, 2]
        jac = np.empty((3, 4))
        mujoco.mj_jac(plant.model, d, jac, None, point, plant.model.body("flange").id)
        # This maximizes over the entire force ball individually on each shaft.
        peak = abs(d.qfrc_bias) + 10 * np.linalg.norm(jac, axis=0)
        assert np.all(peak <= safe["joint_upper_nm"])
