"""Live Anthropic Claude E2E test suite (skipped cleanly when ANTHROPIC_API_KEY is unset)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from bhms.bridges.anthropic_tools import DEFAULT_MODEL  # noqa: E402
from examples.bhms.hifi_lab.run_live_claude_e2e import execute_all_missions  # noqa: E402


@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY", "").strip(),
    reason="live Anthropic E2E test requires ANTHROPIC_API_KEY",
)
@pytest.mark.asyncio
async def test_live_anthropic_claude_full_9_device_e2e(tmp_path: Path) -> None:
    summary = await execute_all_missions(tmp_path, model=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL))
    for mid, mdata in summary["missions"].items():
        assert mdata["oracle"]["passed"], f"{mid} failed Oracle: {mdata['oracle']['checks']}"
    assert summary["all_passed"] is True
