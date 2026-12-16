from collections import Counter
import csv
import shutil

import numpy as np
import pytest

import joint_mount_chd_installed_bom as bom
from joint_mount_chd_pickup_mount import PickupMount, properties
from joint_mount_chd_roboflex_loads import model_for, CatalogMount


def test_bom_rebuild_counts_components_and_continuous_cables(tmp_path, monkeypatch):
    for name in ("assembly-audit.json", "installed-arm.step"):
        (tmp_path / name).symlink_to(bom.OUT / name)
    # Use a module-relative source root for the stand reference path.
    monkeypatch.setattr(bom, "OUT", tmp_path)
    monkeypatch.setattr(bom, "source", lambda path, item: str(path) + " # " + item)
    rows = bom.build()
    by_name = {r["item"]: r for r in rows}
    assert sum(r["STEP_solids"] for r in rows) == 375
    assert (
        by_name["CHD-20-100"]["quantity"],
        by_name["CHD-20-100"]["STEP_solids"],
    ) == (4, 8)
    assert by_name["Power clamp jacket-cap"]["quantity"] == 5
    assert int(by_name["Four-channel half liner"]["quantity"]) == 10
    with (tmp_path / "cad-crosswalk.csv").open() as f:
        cross = list(csv.DictReader(f))
    assert len({r["STEP_occurrence"] for r in cross}) == 375
    assert Counter(r["item"] for r in cross)["DC cable"] == 22
    assert by_name["DC cable"]["unit"] == "m"
    with (tmp_path / "branch-cuts.csv").open() as f:
        cuts = list(csv.DictReader(f))
    assert sum(float(r["allocation_mm"]) for r in cuts) == pytest.approx(
        6451.19, abs=0.005
    )


def test_bom_rejects_changed_installed_step(tmp_path, monkeypatch):
    shutil.copy(bom.OUT / "assembly-audit.json", tmp_path)
    (tmp_path / "installed-arm.step").write_bytes(b"changed STEP")
    monkeypatch.setattr(bom, "OUT", tmp_path)
    with pytest.raises(ValueError, match="STEP changed"):
        bom.build()


def test_model_uses_full_cad_flange_tensor():
    import mujoco

    ref = model_for(CatalogMount)
    fit = model_for(PickupMount)
    body = fit.body("flange")
    p = properties()
    assert float(ref.body("flange").mass[0]) == 0.25
    assert float(body.mass[0]) == pytest.approx(p["mass_kg"], abs=1e-12)
    R = np.zeros(9)
    mujoco.mju_quat2Mat(R, body.iquat)
    R = R.reshape(3, 3)
    np.testing.assert_allclose(
        R @ np.diag(body.inertia) @ R.T, p["inertia_kgm2"], atol=1e-9, rtol=0
    )
    assert float(body.mass[0]) < p["solid_screw_envelope_total_mass_kg"] < 0.25
    np.testing.assert_allclose(body.ipos * 1000, p["center_mm"], atol=1e-12)


def test_seat_prediction_encloses_independent_ball_search():
    from joint_mount_chd_pickup_seat import bound, XY

    rng = np.random.default_rng(1169)
    loads = np.array(
        [[0.0, 0.0, 0.0, 0.0, 0.0, 0.0], [1.2, -0.15, 2.3, 0.012, 0.029, -0.005]]
    )
    result = bound(loads, 0.15)
    force = rng.normal(size=(12000, 3))
    force *= 10 / np.linalg.norm(force, axis=1)[:, None]
    upper = result["upper"]["preload_n"]
    for w in loads:
        F = force + w[:3]
        for z in (0.025, 0.05):
            moment = w[3:] + np.cross([0, 0, z], force)
            moment[:, 2] += 0.004 * np.sign(force[:, 0])
            # Solve the six wrench equations by a minimum-norm distribution
            # over four equal-stiffness three-component contact reactions.
            A = np.zeros((6, 12))
            for i, (x, y) in enumerate(XY):
                A[:3, 3 * i : 3 * i + 3] = np.eye(3)
                A[3:, 3 * i : 3 * i + 3] = [[0, 0, y], [0, 0, -x], [-y, x, 0]]
            patch = (np.c_[F, moment] @ np.linalg.pinv(A).T).reshape(-1, 4, 3)
            needed = patch[:, :, 2] + np.linalg.norm(patch[:, :, :2], axis=2) / 0.15
            assert needed.max() <= upper
    assert upper - result["witness_required_n"] < 0.1


def test_measured_mount_handles_runout_offset_and_empty_inputs():
    from joint_mount_chd_pickup_gauge import evaluate

    dims = dict(
        plate_thickness=10,
        counterbore_depth=6.5,
        counterbore_diameter=11.5,
        clear_hole_diameter=6.6,
        head_height=6,
        head_diameter=10,
        shank_diameter=6,
        length=12,
        male_full_start_from_seat=0.6,
        male_tip_thread_loss=0.2,
        female_full_start=0.3,
        female_full_end=9.6,
        allowed_tip_depth=10,
        axis_offset=0.03,
    )
    row = {"position": "2"} | {
        k + end: v for k, v in dims.items() for end in ("_min", "_max")
    }
    result = evaluate(row, 7.5)
    assert result["geometry_accepted"] and result["margins"][
        "full_thread_overlap_mm"
    ] == pytest.approx(8.0)
    for field, value, outcome in [
        ("male_tip_thread_loss_max", 1, "full_thread_overlap_mm"),
        ("length_max", 14, "tip_clearance_mm"),
        ("axis_offset_max", 0.31, "shank_radial_mm"),
        ("head_height_max", 6.6, "head_recess_mm"),
    ]:
        assert outcome in evaluate(row | {field: value}, 7.5)["failed"]
    with pytest.raises(ValueError):
        evaluate(row | {"plate_thickness_min": ""}, 7.5)
