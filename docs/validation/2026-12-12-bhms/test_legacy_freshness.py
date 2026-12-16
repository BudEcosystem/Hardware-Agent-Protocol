"""Reproduce an expired display poll without depending on how busy the host is."""
import asyncio
from collections import Counter

import pytest

pytest.importorskip("mujoco")

from bhms.bridges import AgentBridge, ToolResult  # noqa: E402
from bhms.client import Client  # noqa: E402
from run_legacy_lab import commissioned_lab, expired_stability, inspect_batch  # noqa: E402

STALE = {"bhmsCode": "STALE", "field": "maxAgeMs", "bound": 1000, "mayHaveActed": False,
         "message": "observation exceeds the requested age at response time"}


@pytest.mark.parametrize("node", [True, False])
def test_only_expired_passive_status_can_be_repolled(node):
    def refusal(**updates):
        error = {**STALE, **updates}
        if node:
            return ToolResult("refused", {"error": error}, failed=True)
        return ToolResult("refused", error=error)

    def allowed(result, effect="none", name="stable", device="scale"):
        args = {"device_id": device, "properties": [name]}
        return expired_stability(result, args, "scale", {"properties": {"stable": {"readEffect": effect}}})

    assert allowed(refusal())
    assert not allowed(refusal(), "transaction")
    assert not allowed(refusal(), name="mass")
    assert not allowed(refusal(), name="resistance")
    assert not allowed(refusal(), device="meter")
    assert not allowed(refusal(field="challenge"))
    assert not allowed(refusal(bhmsCode="DEVICE_UNAVAILABLE"))
    assert not allowed(refusal(mayHaveActed=True))
    assert not allowed(refusal(mayHaveActed=None))


def test_a_stale_poll_cannot_authorize_tare_and_does_not_repeat_a_transaction(tmp_path):
    async def run():
        async with commissioned_lab(tmp_path, 1, 10) as (url, stations):
            station, = stations
            async with await Client.connect(url, token=station.token, strict=True) as client:
                bridge = AgentBridge(client, discovery_tool=True, session_lease_tool=True)
                challenges = []
                calls = Counter()

                async def invoke(tool, args):
                    if tool == "bhms_read" and args["properties"] == ["stable"]:
                        assert args["fresh"] and args["max_age_ms"] == 1000
                        challenges.append(args["challenge"])
                        # Replace the first result with the gateway refusal observed under load.
                        if len(challenges) == 1:
                            return ToolResult("refused", error=STALE)
                        if len(challenges) == 2:
                            assert not station.scale.journal.entries
                    if tool == "bhms_invoke" and args["action"] == "tare":
                        assert len(set(challenges)) >= 2
                    return await bridge.call(tool, args)

                try:
                    rows = await inspect_batch(invoke, station.namespaces, 20000, calls)
                    assert len(challenges) == len(set(challenges))
                    station.check(rows)
                finally:
                    await bridge.aclose()

    asyncio.run(run())
