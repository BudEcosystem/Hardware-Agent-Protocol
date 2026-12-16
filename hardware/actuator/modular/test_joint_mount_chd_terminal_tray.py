import asyncio
import numpy as np
import pytest
import joint_mount_chd_terminal_preflight as preflight
from joint_mount_chd_terminal_tray import (
    DOWN,
    FACE_Z,
    LANES,
    LAPP_0029610,
    PORT_X,
    allocation,
    archived_spans,
    center_y,
    core_path,
    qualify,
)


@pytest.mark.parametrize("i", range(8))
def test_feed_returns_reach_separate_terminal_positions(i):
    edges = core_path(i)
    assert abs(edges[0].start[1] - LANES[i // 2]) == pytest.approx(1.35)
    for a, b in zip(edges, edges[1:]):
        np.testing.assert_allclose(a.at(1), b.start, atol=1e-10)
        np.testing.assert_allclose(a.end_tangent(), b.tangent, atol=1e-10)
    np.testing.assert_allclose(
        edges[-1].at(1), [PORT_X, center_y(i), FACE_Z], atol=1e-10
    )
    np.testing.assert_allclose(edges[-1].end_tangent(), DOWN)
    # Independent polyline length converges to the allocated length.
    length = sum(
        np.linalg.norm(np.diff(e.at(np.linspace(0, 1, 1001)), axis=0), axis=1).sum()
        for e in edges
    )
    row = allocation(i)
    assert length + 38 + 10 == pytest.approx(row["internal_required_mm"], abs=1e-5)
    assert 35 < row["remaining_mm"] < 36
    assert allocation(i, 40)["remaining_mm"] < 0
    assert allocation(i, pitch=5.2)["remaining_mm"] > 35


def test_catalog_minima_cover_all_six_loaded_spans():
    samples = archived_spans()
    assert len(set(name for name, _ in samples)) == 12
    result = qualify(LAPP_0029610, samples)
    assert result["fixed_ok"] and not result["accepted"]
    assert sum("changing" in k for k in result["rejected_moving_spans"]) == 5


@pytest.mark.parametrize("fixed,moving", [(0, 63), (25.2, float("nan"))])
def test_invalid_limits(fixed, moving):
    with pytest.raises(ValueError):
        qualify(dict(fixed_min_mm=fixed, moving_min_mm=moving), archived_spans())


@pytest.mark.parametrize("radius,expected", [(63, False), (50.4, True)])
def test_named_profile_gates_microscope_acquisition(
    tmp_path, monkeypatch, radius, expected
):
    monkeypatch.setattr(preflight, "GUIDED", tmp_path)
    calls = []

    async def acquire(name, height):
        (tmp_path / name).mkdir()
        calls.append((name, height))

    result = asyncio.run(
        preflight.run(
            "case", 35, dict(fixed_min_mm=25.2, moving_min_mm=radius), acquire
        )
    )
    assert calls == ([("case", 35)] if expected else [])
    assert result["cable"]["accepted"] == expected
    assert (tmp_path / "case/cable-preflight.json").is_file()
