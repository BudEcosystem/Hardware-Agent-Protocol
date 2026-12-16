"""Live long-horizon Anthropic Claude perovskite fab pytest suite (skipped when key unset)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from bhms.bridges.anthropic_tools import DEFAULT_MODEL  # noqa: E402
from examples.bhms.autonomous_fab.run_live_fab_campaign import execute_live_fab_campaign  # noqa: E402


@pytest.mark.timeout(480)
@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY", "").strip(),
    reason="live long-horizon Anthropic campaign requires ANTHROPIC_API_KEY",
)
@pytest.mark.asyncio
async def test_live_long_horizon_fab_campaign(tmp_path: Path) -> None:
    out = await execute_live_fab_campaign(tmp_path, model=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL))
    for pid, pdata in out["phases"].items():
        assert pdata["oracle"]["passed"], f"{pid} failed Oracle: {pdata['oracle']['checks']}"
    assert out["all_passed"] is True
