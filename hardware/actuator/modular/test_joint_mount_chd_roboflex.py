import json
import numpy as np
import pytest
from joint_mount_chd_roboflex import DEST, ROOT, MIDDLE, SELECTED, screen
from joint_mount_chd_roboflex_trial import installation_screen


@pytest.mark.parametrize(
    "j,lead",
    [(j, v) for j, leads in enumerate([ROOT, MIDDLE, [SELECTED]]) for v in leads],
)
def test_catalog_twist_at_rest_and_in_motion(j, lead):
    neutral = 15 if j == 0 else 0
    rest = screen(j, lead, np.deg2rad([neutral]))
    assert max(map(abs, rest["twist_range_deg"])) < 1e-10
    moved = screen(j, lead, np.deg2rad([neutral, neutral + 5]))
    assert moved["peak_average_deg_m"] > 0
    assert moved["required_free_twist_length_mm"] > 0
    assert moved["half_length_deg_m"] == pytest.approx(2 * moved["peak_average_deg_m"])


def test_free_twist_length_controls_permission():
    evidence = json.loads((DEST / "motion.json").read_bytes())
    assert installation_screen(evidence, 1)["accepted"]
    assert not installation_screen(evidence, 0.1)["accepted"]
    evidence["spans"].pop()
    with pytest.raises(ValueError, match="incomplete"):
        installation_screen(evidence, 1)


@pytest.mark.parametrize("invalid", [0, 2, float("nan")])
def test_invalid_free_length(invalid):
    with pytest.raises(ValueError):
        installation_screen({}, invalid)


def test_reject_nonfinite_observations():
    evidence = json.loads((DEST / "motion.json").read_bytes())
    evidence["spans"][0]["twist_range_deg"][0] = float("nan")
    with pytest.raises(ValueError):
        installation_screen(evidence, 1)


def test_relative_work_order_uses_same_absolute_root_for_frames_and_receipt(
    monkeypatch, tmp_path
):
    import asyncio
    from pathlib import Path
    import joint_mount_chd_roboflex_trial as trial

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(trial, "model_digest", lambda: trial.acceptance.CHECKPOINT)
    seen = []

    async def simulate(name, folder, *, inspection_type):
        from joint_mount_chd_field_motion_trial import FieldMotionInspection

        assert inspection_type is FieldMotionInspection
        seen.append(folder)
        assert folder.is_absolute()
        (folder / name).mkdir()
        (folder / name / "frame.png").write_bytes(b"test-only")
        return {"files": ["frame.png"]}

    monkeypatch.setattr(trial.acceptance, "run_case", simulate)
    asyncio.run(trial.acquire(Path("relative"), 1))
    assert seen == [tmp_path / "relative"]
    assert (seen[0] / trial.CASE / "frame.png").is_file()
    receipt = json.loads((seen[0] / "installation.json").read_text())
    assert receipt["state"] == "acquired"


def test_missing_input_does_not_reserve_work_order_directory(monkeypatch, tmp_path):
    import asyncio
    import joint_mount_chd_roboflex_trial as trial

    monkeypatch.setattr(trial, "sources", lambda: {"missing": tmp_path / "unavailable"})
    with pytest.raises(FileNotFoundError):
        asyncio.run(trial.acquire(tmp_path / "work-order", 1))
    assert not (tmp_path / "work-order").exists()


def test_torque_fit_rejects_incomplete_and_unmeasured_bench_sheets():
    from joint_mount_chd_roboflex_measure import schedule, fit

    rows, _ = schedule()
    with pytest.raises(ValueError):
        fit(rows[:-1])
    with pytest.raises(ValueError):
        fit(rows)
    for r in rows:
        r.update(
            bare_nm=0,
            dressed_nm=0,
            gravity_delta_nm=0,
            gravity_error_nm=-0.01,
            each_reading_error_nm=0.1,
        )
    with pytest.raises(ValueError, match="gravity"):
        fit(rows)


def test_refusal_verification_rebuilds_installed_scene_and_rejects_motion(tmp_path):
    from joint_mount_chd_roboflex_trial import CASE, verify

    original = DEST / "field-motion/short-free-length/installation.json"
    (tmp_path / "installation.json").write_bytes(original.read_bytes())
    verify(tmp_path)
    report = json.loads((tmp_path / "installation-verification.json").read_bytes())
    assert not report["cable_screen"]["accepted"] and report["preflight"]["accepted"]
    (tmp_path / CASE).mkdir()
    with pytest.raises(ValueError, match="refusal evidence"):
        verify(tmp_path)
