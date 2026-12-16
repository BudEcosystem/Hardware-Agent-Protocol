from pathlib import Path

import numpy as np
import pytest

from bead_volume import BeadCamera, FIELDS
from joint_mount_chd_fractional_trial import installation, read, FILE
from joint_mount_chd_fractional_audit import fit
from joint_mount_chd_detector_bench import disposition


def test_optics_installation_preserves_the_authenticated_crop():
    name = "offset-bright"
    task = read(FILE)["cases"][name]
    base = BeadCamera(field=task["installed_field"])
    with installation(name, task) as alias:
        shifted = BeadCamera(field=alias)
        assert np.array_equal(shifted.volume, base.volume)
        np.testing.assert_equal(shifted.spec.origin, base.spec.origin)
        np.testing.assert_allclose(
            np.subtract(shifted.spec.home, base.spec.home),
            [*task["installation_xy_px"], 0],
        )
        with pytest.raises(ValueError, match="duplicate"), installation(name, task):
            pass
    assert alias not in FIELDS


def test_independent_registration_on_stationary_shutters():
    a = np.random.default_rng(581).normal(60, 12, (48, 48))
    result = fit(a, a)
    assert result["xy"] == [0.0, 0.0] and result["rms"] < 1e-12


@pytest.mark.parametrize(
    "error,uncertainty,result",
    [
        (0.014, 0.02, "within tolerance"),
        (0.07, 0.015, "outside tolerance"),
        (0.049, 0.01, "inconclusive"),
    ],
)
def test_gauge_uncertainty_decision(error, uncertainty, result):
    assert disposition(error, uncertainty, 0.05) == result


def test_detector_lattice_moves_with_measured_home():
    from joint_mount_chd_fractional_grid import grid_target

    assert grid_target(30.61, 0.25, 0.40625) == 32.375
    assert grid_target(-22.46, 0.25, -0.640625) == -23.4375


def test_measured_calibration_requires_independent_tagged_phases():
    from copy import deepcopy
    from joint_mount_chd_fractional_trial import OUT
    from joint_mount_chd_detector_bench import reduce_sheet
    import json
    from tempfile import TemporaryDirectory

    base = OUT / "measured-phases"
    sheet = json.loads((base / "worksheet.json").read_bytes())
    # Resolve the real image entries so these independent malformed fixtures
    # can be checked without writing into the optical evidence directory.
    for rows in list(sheet["gallery"].values()) + [sheet["trials"]]:
        for row in rows:
            for f in row["exposures"]:
                f["file"] = str((base / f["file"]).resolve())
    with TemporaryDirectory() as tmp:
        p = Path(tmp) / "sheet.json"
        invalid = deepcopy(sheet)
        invalid["gallery"]["target"][0]["image_plane_displacement_xy_um"] = [0.3, 0]
        p.write_text(json.dumps(invalid))
        with pytest.raises(ValueError, match="quarter-pixel phase"):
            reduce_sheet(p)
        invalid = deepcopy(sheet)
        invalid["trials"][0]["exposures"] = invalid["gallery"]["target"][0]["exposures"]
        p.write_text(json.dumps(invalid))
        with pytest.raises(ValueError, match="reused"):
            reduce_sheet(p)
