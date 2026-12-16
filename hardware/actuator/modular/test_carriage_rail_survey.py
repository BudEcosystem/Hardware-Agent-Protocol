import copy
from types import SimpleNamespace
import numpy as np
import pytest
from assembly_scan.scan_motion.carriage_rail_survey import (
    OUT,
    PORTAL,
    RailContact,
    fit,
    read,
    save,
    rail_pose,
    validate_witness,
)
from assembly_scan.scan_motion.carriage_rail_screen import independent_seat

DESIGN = read(PORTAL / "design.json")
SURVEY = read(OUT / "rail-survey.json")


def test_finite_contact_matches_independent_rigid_frame():
    q = np.array([0.39, -0.63, 1.4])
    eye = np.array([180.0, 200.0, 320.0])
    profile = read(OUT / "rail-plant.json")["surfaces"]
    shift, rot = rail_pose(profile, q, eye, DESIGN)
    delta, rv = independent_seat(
        profile, q[None, :], eye[None, :] / 1000, SimpleNamespace(**DESIGN["bridge"])
    )
    np.testing.assert_allclose(shift, delta[0] * 1000, atol=2e-6)
    np.testing.assert_allclose(rot, rv[0], atol=1e-9)


def test_measured_positions_cannot_be_reordered():
    corrupted = copy.deepcopy(SURVEY)
    corrupted["rails"]["X1"]["x_m"].reverse()
    with pytest.raises(ValueError, match="coverage"):
        fit(corrupted, read(OUT / "rail-witness.json"), DESIGN)


def test_guard_recovers_and_expiry_is_checked_on_cached_measurement(tmp_path):
    witness = read(OUT / "mechanical/current-witness.json")
    path = tmp_path / "witness.json"
    guard = RailContact(SURVEY, DESIGN, path)
    stamp = witness["captured_unix_ns"]
    with pytest.raises(ValueError, match="unreadable"):
        guard.current(stamp)
    save(path, witness)
    guard.current(stamp)
    with pytest.raises(ValueError, match="expired"):
        guard.current(stamp + 1800 * 10**9 + 1)
    witness["installation"] = "replacement"
    save(path, witness)
    with pytest.raises(ValueError, match="another installation"):
        guard.current(stamp)
    witness["installation"] = SURVEY["installation"]
    save(path, witness)
    assert guard.current(stamp)["instrument"] == "two-sphere-shoe"


def test_traverse_requires_native_sphere_readings_and_detects_local_damage():
    good = read(OUT / "mechanical/current-witness.json")
    good["traverse"]["Y1"]["target_readings_um"][4][1][1] += 1.0
    with pytest.raises(ValueError, match="native sphere"):
        validate_witness(SURVEY, DESIGN, good, good["captured_unix_ns"])
    bad = read(OUT / "shoe-local-defect/witness.json")
    assert fit(SURVEY, bad, DESIGN)[1] < 2
    with pytest.raises(ValueError, match="local rail deviation"):
        validate_witness(SURVEY, DESIGN, bad, bad["captured_unix_ns"])


def test_refine_neighboring_focus_positions_with_indistinguishable_scores():
    from rack_autofocus import unresolved_peak_midpoint

    scores = {
        0.0: 653.1,
        10.64: 815.1,
        22.64: 1140.7,
        34.64: 1078.3,
        24.57: 1179.0,
        30.21: 1179.7,
    }
    assert unresolved_peak_midpoint(scores) == pytest.approx(27.39)
    scores[24.57] = 1100.0
    assert unresolved_peak_midpoint(scores) is None
    assert unresolved_peak_midpoint({0.0: 1.0, 10.0: 10.1, 20.0: 10.0}) is None
