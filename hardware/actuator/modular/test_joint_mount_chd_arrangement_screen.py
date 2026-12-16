import math

import numpy as np
from joint_mount_chd_arrangement_screen import best_mount, tilt_limit, DEST
from joint_mount_chd_layout import CandidateLayout
import json


def test_orientation_minimax_contains_analytic_value():
    # With three orthogonal gravity sensitivities, the best orientation
    # shares its direction cosines equally across all three shafts.
    G = np.eye(3) * 40
    result = best_mount(G, np.repeat(3.0, 3))
    assert result["lower_nm"] <= 40 / math.sqrt(3) + 3 <= result["attained_nm"]
    angle = tilt_limit(np.array([[40.0, 0.0, 0.0]]), np.array([3.0]), 23)
    assert math.isclose(angle, 30)
    assert tilt_limit(np.array([[0.0, 0.0, 30.0]]), np.array([0.0]), 28) == 0


def test_exported_six_axis_matches_checked_mcp_and_cad():
    load = lambda f: json.loads((DEST / f).read_bytes())
    ref = CandidateLayout.read(DEST / "six-axis.json").identity
    cad = load("cad-readback.json")
    mcp = load("six-axis-mcp.json")
    six = load("arrangements.json")["six-axis"]
    assert ref == cad["assembly"] == mcp["healthy"]["assembly"] == six["assembly"]
    assert six["mount_minimax"]["lower_nm"] > 58
    assert (
        mcp["challenge"]["effect"] == "none"
        and not mcp["challenge"]["error"]["mayHaveActed"]
    )
    assert mcp["supported"]["settled_angles"] == mcp["remaining_pose"]
