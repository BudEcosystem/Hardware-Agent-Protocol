import numpy as np
import pytest

from joint_mount_chd_dial_registration import residual
from joint_mount_chd_field_motion import register


@pytest.mark.parametrize("axis, direction", [(0, -1), (0, 1), (1, -1), (1, 1)])
def test_compensation_preserves_command_and_detects_slip_on_same_axis(axis, direction):
    # Two crops of a common, textured plane; use independent crop centers instead
    # of running the monitor's resampler to synthesize detector motion.
    plane = np.random.default_rng(13).normal(180, 25, (80, 80)).astype(np.float32)
    reference = plane[16:64, 16:64]
    expected = np.eye(2)[axis].astype(int) * 2 * direction
    for extra, target in ((0, "within window"), (3 * direction, "displaced")):
        dx, dy = expected + np.eye(2)[axis].astype(int) * extra
        image = plane[16 - dy : 64 - dy, 16 - dx : 64 - dx]
        assert (
            register(reference, image, ("stage_x", "stage_y")[axis])["state"]
            == "within window"
        )
        assert residual(reference, image, expected) == target


def test_unobservable_motion_and_invalid_readbacks():
    pixels = np.full((48, 48), 100, np.uint16)
    assert residual(pixels, pixels, (0.5, 0)) == "unresolved"
    assert residual(pixels, pixels, (6, 0)) == "unresolved"
    with pytest.raises(ValueError):
        residual(pixels, pixels, (np.nan, 0))


def test_calibration_is_bound_to_observed_motion_and_detector():
    import json
    from joint_mount_chd_shutter_coverage import OUT
    from joint_mount_chd_stage_shutter import stage_matrix
    from joint_mount_chd_stage_calibration import fit

    data = json.loads((OUT / "stage-calibration/calibration.json").read_bytes())
    matrix = stage_matrix(data, data["volume_sha256"])
    assert np.linalg.matrix_rank(matrix) == 2
    with pytest.raises(ValueError, match="different optical"):
        stage_matrix(data, "different volume")
    with pytest.raises(ValueError, match="measured image travel"):
        stage_matrix(
            dict(data, matrix_px_per_degree=matrix[:, ::-1].tolist()),
            data["volume_sha256"],
        )
    with pytest.raises(ValueError, match="independent"):
        fit([r for r in data["observations"]["training"] if r["knob"] == "stage_x"])


def test_interrupted_work_order_closes_receipt(tmp_path, monkeypatch):
    import asyncio
    import json
    import joint_mount_chd_roboflex_trial as trial

    def cancel(mount, fraction):
        raise asyncio.CancelledError()

    monkeypatch.setattr(trial, "preflight", cancel)
    folder = tmp_path / "interrupted"
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(trial.acquire(folder, 1))
    record = json.loads((folder / "installation.json").read_bytes())
    assert record["state"] == "interrupted"
    assert record["ended_at"] >= record["started_at"]
    assert "capture" not in record
