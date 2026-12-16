from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from bead_volume import SCALE
from joint_mount_chd_site_audit import bilinear, filtered
from joint_mount_chd_site_focus import photometry, xy_at
from rack_bead_focus import Inconclusive


def png(array):
    buffer = BytesIO()
    Image.fromarray(array.astype("uint8")).save(buffer, format="PNG")
    return buffer.getvalue()


def test_fixed_lateral_site_rejects_bright_off_site_feature():
    y, x = np.mgrid[:48, :48]
    marked = np.exp(-((x - 15.25) ** 2 + (y - 25.5) ** 2) / 8)
    rows = []
    for level, scene in zip([10, 60, 15], [80, 100, 140], strict=True):
        artifact = np.exp(-((x - 34) ** 2 + (y - scene / 5) ** 2) / 8)
        raw = png(5 + level * marked + scene * artifact)
        rows.append(photometry(raw, [15.25, 25.5]))
        assert rows[-1]["local_dn"] == pytest.approx(
            bilinear(filtered(raw), 15.25, 25.5)
        )
    assert np.argmax([r["local_dn"] for r in rows]) == 1
    assert np.argmax([r["brightest_dn"] for r in rows]) == 2


def test_lateral_registration_uses_measured_stage_and_rejects_invalid_aperture():
    mark = dict(xy=[22.5, 28.25], stage_deg=[10, -15])
    assert xy_at(mark, dict(stage_x=15, stage_y=-5)) == pytest.approx(
        np.asarray(mark["xy"]) - SCALE[:2] * [5, 10]
    )
    for bad in [float("nan"), 10000]:
        with pytest.raises(Inconclusive):
            xy_at(mark, dict(stage_x=bad, stage_y=0))
    assert photometry(png(np.full((48, 48), 21)), mark["xy"])["local_dn"] == 0
