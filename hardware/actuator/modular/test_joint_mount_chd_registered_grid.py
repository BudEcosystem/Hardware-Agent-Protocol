import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_lateral import RegisteredXYInspection
from joint_mount_chd_parked_gate import identify, vector
from joint_mount_chd_registered_grid import RegisteredGridInspection
from stage_calibration import fit_stage
from rack_bead_focus import Inconclusive
from test_joint_mount_chd_lateral import spot


def test_parked_field_requires_three_unique_matches_and_sufficient_contrast():
    a, b = spot(16, 17), spot(30, 33)
    gallery = {k: [vector(decoded(v))] for k, v in [("a", a), ("b", b)]}
    assert identify([a] * 3, gallery, "a")["released"]
    assert not identify([a, b, a], gallery, "a")["released"]
    assert not identify([spot(level=0)] * 3, gallery, "a")["released"]
    assert not identify([a] * 3, dict(gallery, duplicate=gallery["a"]), "a")["released"]


def test_rotated_skewed_calibration_and_degenerate_travel():
    m = np.array([[0.02, -0.31], [0.24, 0.04]])

    def row(d):
        return dict(dials_deg=d, image_shift_px=m @ d)

    ds = [[0, 10], [10, 5], [-5, -9], [-10, 0]]
    np.testing.assert_allclose(fit_stage([row(d) for d in ds]), m)
    with pytest.raises(ValueError, match="independent measured travel"):
        fit_stage([row([d, 0]) for d in (5, 10, 15)])


@pytest.mark.parametrize(
    "latest,signals,reason",
    [
        (3000, [], None),
        (500, [120, 120, 2], "dark"),
        (500, [90, 100, 99, 95, 91], "interior"),
        (500, [10, 20, 40, 30, 20, 39], None),
    ],
)
def test_native_intensity_trigger_and_holds(monkeypatch, latest, signals, reason):
    async def no_focus(*args):
        pass

    monkeypatch.setattr(RegisteredXYInspection, "focus", no_focus)
    rig = object.__new__(RegisteredGridInspection)
    rig.op = SimpleNamespace(
        calls=[dict(name="stream_frames", result=[dict(peak_dn=latest)] * 3)]
    )
    rig.dials = dict(stage_x=0, stage_y=0, focus=0, light=0)
    rig.last = dict(frame_id="parked")
    rig.grid_decisions = []
    rig.sampling = dict(sections=[])
    levels = iter(signals)

    async def position(axis, target):
        signal = next(levels) if axis == "focus" else 500
        return [
            dict(frame_id=str(i), peak_dn=signal, bead_center_px=[23.5, 23.5])
            for i in range(3)
        ]

    rig.position = position
    if reason:
        with pytest.raises(Inconclusive, match=reason):
            asyncio.run(rig.focus([], "refine"))
    else:
        asyncio.run(rig.focus([], "refine"))
    assert rig.grid_decisions[0]["triggered"] == bool(signals)
    if signals and not reason:
        assert rig.sampling["winning_section"] == 0
