"""Regression tests for guide load direction and independent native camera evidence."""

import numpy as np
import pytest
from joint_mount_chd_native_spot import refine
from joint_mount_chd_visual import coarse_coordinates
from joint_mount_chd_visual_challenge import encode


def test_coarse_coordinate_requires_one_bounded_reading():
    assert coarse_coordinates("- X coordinate: 16\n- Y coordinate: 28")["x"] == 16
    assert coarse_coordinates("spot at (15.5, 24)")["y"] == 24
    for text in ("No spot", "(15, 24) or (34, 12)", "X: 48 Y: 20", "X: 12 X: 14 Y: 3"):
        assert coarse_coordinates(text)["status"] == "hold"


def test_native_fit_rejects_disagreement_and_ambiguous_field():
    y, x = np.indices((48, 48))
    spot = 3000 * np.exp(-((x - 16.3) ** 2 + (y - 29.7) ** 2) / 4)
    raw = encode(np.uint16(spot + 13))
    v = dict(status="located", x=17, y=29)
    answer, _ = refine(raw, v)
    assert np.hypot(answer["x"] - 16.3, answer["y"] - 29.7) < 0.05
    assert refine(raw, {**v, "x": 30})[0]["status"] == "hold"
    assert (
        refine(encode(np.uint16(13 + spot + np.roll(spot, 16, axis=1))), v)[0]["status"]
        == "hold"
    )
    hot = np.zeros((48, 48), np.uint16)
    hot[30, 16] = 4095
    assert refine(encode(hot), v)[0]["status"] == "hold"


def test_loaded_nose_and_two_point_balance_under_oblique_force():
    from joint_mount_chd_force_envelope import (
        inputs,
        blind_directions,
        screen_insertion,
    )

    _, q, state, terms = next(inputs(100000))
    for force in ([0, 0, -10], 10 * dict(blind_directions())["39"]):
        r = screen_insertion(
            "focus", q, *state, guide_compliance=terms, local_force_n=force
        )
        assert r["radial_and_tilt_pass"] and r["max_residual_n"] < 2e-7
        assert r["peak_guide_radial_n"] <= 20


def test_invalid_guide_force_ceiling():
    from joint_mount_guide_contact import Guide

    for bad in (0, -1, np.nan, np.inf):
        with pytest.raises(ValueError, match="force ceiling"):
            Guide(radial_force_ceiling_n=bad)


@pytest.mark.asyncio
async def test_reported_fault_interlocks_before_a_model_requested_move():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from rack_bead_focus import Inspection, Inconclusive

    op = SimpleNamespace(fault=None, move=AsyncMock())
    i = Inspection(op)
    i.last = dict(frame_id="frame", bead_center_px=[22, 23], peak_dn=2200)
    i.capture = AsyncMock()

    async def decide(*_):
        op.fault = "focus drive fault during decision"
        return "survey_focus"

    with pytest.raises(Inconclusive, match="drive fault"):
        await i.inspect("model", [], decide)
    op.move.assert_not_awaited()
    i.capture.reset_mock()
    with pytest.raises(Inconclusive, match="drive fault"):
        await i.inspect("model", [], decide)
    i.capture.assert_not_awaited()
