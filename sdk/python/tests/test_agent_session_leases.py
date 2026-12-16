"""Explicit ownership across multi-tool agent workflows."""
import asyncio
from types import SimpleNamespace

import pytest

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.testing.conformance_device import build
from bhms.testing.memory import connect_in_process

MOTION = "axis-1/motion"
CLAMP = "axis-1/clamp"


@pytest.fixture
async def rig(tmp_path):
    srv, _ = build(state_dir=str(tmp_path))
    async with srv, await Client.from_transport(await connect_in_process(srv.rpc), strict=True) as client:
        bridge = AgentBridge(client, session_lease_tool=True)
        try:
            yield bridge, client
        finally:
            await bridge.aclose()


async def test_renewal_tracks_granted_session_duration_after_acquire_and_explicit_change(rig, monkeypatch):
    bridge, client = rig
    renewed = asyncio.Queue()
    send = client.leases_renew

    async def record(lease_id, ttl_ms):
        result = await send(lease_id, ttl_ms)
        renewed.put_nowait((lease_id, result.lease.ttl_ms))
        return result

    monkeypatch.setattr(client, "leases_renew", record)
    claim = await bridge.call("bhms_lease", {"operation": "acquire", "resources": [MOTION], "ttl_ms": 600})
    identity = claim.data["lease"]["leaseId"]
    async with asyncio.timeout(2):
        assert await renewed.get() == (identity, 600)
        result = await bridge.call("bhms_lease", {"operation": "renew", "ttl_ms": 900})
        assert result.data["lease"]["ttlMs"] == 900
        assert await renewed.get() == (identity, 900)  # explicit
        assert await renewed.get() == (identity, 900)  # automatic
    assert not (await bridge.call("bhms_lease", {"operation": "release"})).is_error
    assert not (await client.leases_list()).leases


async def test_concurrent_explicit_claims_cannot_orphan_a_renewing_lease(rig):
    bridge, client = rig
    results = await asyncio.gather(*(
        bridge.call("bhms_lease", {"operation": "acquire", "resources": [resource]})
        for resource in (MOTION, CLAMP)
    ))
    assert sum(not r.is_error for r in results) == 1
    [refused] = [r for r in results if r.is_error]
    assert refused.error["bhmsCode"] == "LEASE_CONFLICT"
    assert len((await client.leases_list()).leases) == 1
    await bridge.aclose()
    assert not (await client.leases_list()).leases


async def test_status_detects_server_side_loss_without_acquiring_a_replacement(rig):
    bridge, client = rig
    claim = await bridge.call("bhms_lease", {"operation": "acquire", "resources": [MOTION]})
    identity = claim.data["lease"]["leaseId"]
    await client.leases_release(identity)
    status = await bridge.call("bhms_lease", {"operation": "status"})
    assert not status.data["active"] and status.data["leaseId"] == identity
    assert bridge.stats.leases_acquired == 1 and not (await client.leases_list()).leases


PROGRAM = {"bhmsProgram": "2026-11-13", "name": "calibrate", "description": "Move to a reference.",
           "input": {"type": "object", "additionalProperties": False, "properties": {}}, "maxDurationMs": 10000,
           "steps": [{"kind": "invoke", "id": "a", "deviceId": "axis-1",
                      "action": "move_to", "arguments": {"position": 5}}]}


async def test_list_own_leases_and_use_one_for_inline_program(rig):
    bridge, client = rig
    claim = await bridge.call("bhms_lease", {"operation": "acquire", "resources": [MOTION]})
    plan = await bridge.call("bhms_run_program", {"program": PROGRAM, "arguments": {}, "operation_key": "cal"})
    assert not plan.is_error, plan.summary
    assert plan.data["operation"]["leaseId"] == claim.data["lease"]["leaseId"]
    assert plan.data["operation"]["state"] == "completed"
    listing = await bridge.call("bhms_lease", {"operation": "list"})
    assert not listing.is_error and listing.data["leases"] == [claim.data["lease"]]
    assert bridge.stats.leases_acquired == 1


@pytest.mark.parametrize("fault", ["renew", "release", "timer", "status", "wrong_release"])
async def test_interrupted_session_refuses_new_work_but_allows_passive_readback(rig, monkeypatch, fault):
    bridge, client = rig
    failed = asyncio.Event()

    async def lose_reply(*args, **kwargs):
        failed.set()
        raise ConnectionError("no confirmation")

    async def wrong_release(lease_id):
        failed.set()
        # A valid response for a different request must not clear our claim.
        grant = (await client.leases_list()).leases[0]
        return SimpleNamespace(lease=grant.model_copy(update={"state": "released", "fence": grant.fence + 1}))

    claim = await bridge.call("bhms_lease", {"operation": "acquire", "resources": [MOTION], "ttl_ms": 1200})
    identity = claim.data["lease"]["leaseId"]
    with monkeypatch.context() as patch:
        method = {"status": "list", "wrong_release": "release", "timer": "renew"}.get(fault, fault)
        patch.setattr(client, "leases_" + method, wrong_release if fault == "wrong_release" else lose_reply)
        if fault == "timer":
            await asyncio.wait_for(failed.wait(), 2)
        else:
            assert (await bridge.call("bhms_lease", {"operation": "status" if fault == "status" else method})).is_error
    assert failed.is_set()
    # The old lease is still live on the server. Sending a stale ID would succeed.
    assert [lease.lease_id for lease in (await client.leases_list()).leases] == [identity]
    for tool, args in [
        ("bhms_invoke", {"device_id": "axis-1", "action": "pulse", "arguments": {"count": 1}}),
        ("bhms_read", {"device_id": "axis-1", "property": "fifo", "fresh": True}),
        ("bhms_read", {"device_id": "axis-1", "properties": ["fifo"], "fresh": True}),
        ("bhms_run_program", {"program": PROGRAM, "arguments": {}}),
    ]:
        refused = await bridge.call(tool, args)
        assert refused.is_error and refused.error["bhmsCode"] == "STALE", refused.summary
    counters = await client.request("x-conformance/counters", {})
    assert counters["fifo_reads"] == counters["counter"] == 0
    for field in [{"property": "position"}, {"properties": ["position", "counter"]}]:
        readback = await bridge.call("bhms_read", {"device_id": "axis-1", "fresh": True, **field})
        assert not readback.is_error, readback.summary
    status = await bridge.call("bhms_lease", {"operation": "status"})
    assert not status.data["active"] and status.data["leaseId"] == identity
    assert (await bridge.call("bhms_lease", {"operation": "renew"})).is_error
    assert (await bridge.call("bhms_lease", {"operation": "acquire", "resources": [CLAMP]})).is_error
    assert not (await bridge.call("bhms_lease", {"operation": "release"})).is_error
    assert not (await client.leases_list()).leases
