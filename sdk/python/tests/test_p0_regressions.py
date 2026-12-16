"""P0 safety, security, durability, and stop regression tests (PY1-PY7 + schema/store/MCP fixes)."""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path

import pytest

from bhms.bridges.core import AgentBridge
from bhms.bridges.mcp import build_server, http_app, sdk_generation
from bhms.client.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.policy import _narrow
from bhms.protocol import schema as schema_module
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy
from bhms.runtime.store import Store
from bhms.server.context import ActionContext, Canceled, Reading
from bhms.server.decorators import Range
from bhms.server.server import DeviceServer
from bhms.testing.memory import connect_in_process
from bhms.transport.base import Peer


def _peer(uid: int) -> Peer:
    return Peer("unix", address="in-process", uid=uid)


async def test_py1_policy_narrow_checks_defaults_and_strips_unsafe_defaults() -> None:
    fired_at: list[float] = []
    pol = Policy({
        "agent": {
            "uids": [os.getuid()],
            "scopes": ["read", "invoke:laser-1/*"],
            "bounds": {"laser-1/fire": {"power_mw": {"maximum": 50}}},
        }
    }, trust_same_uid=False)
    srv = DeviceServer("py1", policy=pol, store=None)
    dev = srv.device("laser-1", name="Laser", summary="Laser", capabilities=["bhms.laser"], resources=["laser-1/beam"])

    @dev.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    async def fire(power_mw: Range(0, 500, unit="mW") = 400) -> None:
        fired_at.append(power_mw)

    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(os.getuid())))
        with pytest.raises(BhmsError) as info:
            await client.actions_invoke("laser-1", "fire", {}, wait_ms=500)
        assert info.value.bhms_code == "OUT_OF_RANGE"
        assert fired_at == []
        narrowed = _narrow(dev.description(), {"fire": {"power_mw": {"maximum": 50}}})
        inp = narrowed["actions"]["fire"]["input"]
        assert "default" not in inp["properties"]["power_mw"]
        assert "power_mw" in inp.get("required", [])
        await client.close()
    finally:
        await srv.close()


async def test_py2_finalized_budget_not_refunded_after_prune(tmp_path: Path) -> None:
    store_path = tmp_path / "budgets.sqlite3"
    pol = Policy({
        "op": {
            "uids": [os.getuid()],
            "scopes": ["read", "invoke:pump-1/*"],
            "budgets": [{"id": "vol", "action": "pump-1/*", "quantity": "/ul", "unit": "uL", "total": 500}],
        }
    }, trust_same_uid=False)
    for step in (1, 2):
        srv = DeviceServer("py2", policy=pol, store=store_path)
        dev = srv.device("pump-1", name="Pump", summary="Pump", capabilities=["bhms.pump"], resources=["pump-1/axis"])

        @dev.action(effect="irreversible", idempotency="relative", max_duration_ms=500)
        async def dispense(ul: Range(1, 500, unit="uL")) -> None:
            return None

        await srv.start()
        client = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(os.getuid())))
        try:
            if step == 1:
                res = await client.actions_invoke("pump-1", "dispense", {"ul": 500}, wait_ms=500)
                assert res.operation.state == "completed"
                srv.budgets._flush_deferred()
                pruned = srv.store.prune_operations(["completed", "failed", "canceled", "rejected"], 2**62)
                assert pruned == 1
            else:
                with pytest.raises(BhmsError) as info:
                    await client.actions_invoke("pump-1", "dispense", {"ul": 1}, wait_ms=500)
                assert info.value.bhms_code == "OUT_OF_RANGE"
        finally:
            await client.close()
            await srv.close()


async def test_py3_agent_bridge_renews_lease_during_long_wait_ms() -> None:
    pol = Policy({"a": {"uids": [os.getuid()], "scopes": ["read", "lease", "invoke:stage-1/*"]}}, trust_same_uid=False)
    srv = DeviceServer("py3", policy=pol, store=None, lease_min_ttl_ms=200, lease_max_ttl_ms=5000)
    dev = srv.device("stage-1", name="Stage", summary="Stage", capabilities=["bhms.stage"], resources=["stage-1/axis"])

    @dev.action(effect="reversible", idempotency="relative", requires_lease=True, max_duration_ms=5000,
                on_lease_loss="cancel", cancel="supported")
    async def long_move(ctx: ActionContext) -> None:
        for _ in range(18):
            if ctx.cancelled.is_set():
                raise Canceled("lease lost")
            await asyncio.sleep(0.05)

    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(os.getuid())))
        bridge = AgentBridge(client, lease_ttl_ms=250)
        out = await bridge.call("bhms_invoke", {
            "device_id": "stage-1", "action": "long_move", "arguments": {}, "wait_ms": 5000,
        })
        assert not out.is_error
        assert out.structured["operation"]["state"] == "completed"
        await bridge.aclose()
        await client.close()
    finally:
        await srv.close()


async def test_py4_explicit_lease_release_fences_and_cancels_running_op() -> None:
    pol = Policy({
        "p1": {"uids": [2001], "scopes": ["read", "lease", "invoke:arm-1/*"]},
        "p2": {"uids": [2002], "scopes": ["read", "lease", "invoke:arm-1/*"]},
    }, trust_same_uid=False)
    srv = DeviceServer("py4", policy=pol, store=None)
    dev = srv.device("arm-1", name="Arm", summary="Arm", capabilities=["bhms.arm"], resources=["arm-1/motion"])
    started = asyncio.Event()
    finished_normally: list[bool] = []

    @dev.action(effect="reversible", idempotency="relative", requires_lease=True, max_duration_ms=5000,
                on_lease_loss="cancel", cancel="supported")
    async def slow_hold(ctx: ActionContext) -> None:
        started.set()
        for _ in range(20):
            if ctx.cancelled.is_set():
                raise Canceled()
            await asyncio.sleep(0.02)
        finished_normally.append(True)

    await srv.start()
    try:
        c1 = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(2001)))
        l1 = (await c1.leases_acquire(["arm-1/motion"], 5000)).lease
        t1 = asyncio.create_task(c1.actions_invoke("arm-1", "slow_hold", {}, lease_id=l1.lease_id, wait_ms=2000))
        await started.wait()
        await c1.leases_release(l1.lease_id)
        op1 = (await t1).operation
        assert op1.state == "canceled"
        assert finished_normally == []
        await c1.close()
    finally:
        await srv.close()


async def test_py5_require_fresh_respects_leases_and_gateway_handles_unbounded_age(tmp_path: Path) -> None:
    pol = Policy({
        "p1": {"uids": [2001], "scopes": ["read", "lease", "invoke:mux-1/*"]},
        "p2": {"uids": [2002], "scopes": ["read", "lease", "invoke:mux-1/*"]},
    }, trust_same_uid=False)
    srv = DeviceServer("py5", policy=pol, store=None)
    dev = srv.device("mux-1", name="Mux", summary="Mux", capabilities=["bhms.sensor"],
                     resources=["mux-1/bus", "mux-1/heater"])

    @dev.property(evidence="measured", read_effect="transaction", requires_lease=False, resources=["mux-1/bus"])
    async def unleased_tx() -> Range(0, 10, unit="V"):
        return Reading(3.3, quality="valid", latency_ms=None)

    @dev.property(evidence="measured", read_effect="transaction", requires_lease=True, resources=["mux-1/bus"])
    async def leased_tx() -> Range(0, 10, unit="V"):
        return 5.0

    @dev.action(effect="reversible", idempotency="absolute", max_duration_ms=1000,
                requires_lease=False, resources=["mux-1/heater"], requires_fresh=[("leased_tx", 1000)])
    async def heat(power: Range(0, 100, unit="W")) -> None:
        return None

    await srv.start()
    try:
        c1 = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(2001)))
        c2 = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(2002)))
        l2 = (await c2.leases_acquire(["mux-1/bus"], 5000)).lease
        with pytest.raises(BhmsError) as exc_info:
            await c1.actions_invoke("mux-1", "heat", {"power": 10}, wait_ms=500)
        assert exc_info.value.bhms_code == "LEASE_REQUIRED"
        with pytest.raises(BhmsError) as exc_tx:
            await c1.properties_read("mux-1", "unleased_tx", fresh=True)
        assert exc_tx.value.bhms_code == "LEASE_CONFLICT"
        await c2.leases_release(l2.lease_id)
        obs_fresh = (await c1.properties_read("mux-1", "unleased_tx", fresh=True)).observation
        assert obs_fresh.value == 3.3 and obs_fresh.age_ms is None

        srv.set_policy(Policy({"gw": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}}, trust_same_uid=True))
        cfg = GatewayConfig(
            id="gw-py5", state_dir=tmp_path / "gw", listen=(),
            principals={"p1": {"uids": [2001], "scopes": ["read", "lease", "invoke:up/*/*"]}},
            trust_same_uid=False,
            upstreams=(UpstreamConfig(name="up", connector=lambda: connect_in_process(srv.rpc)),),
        )
        async with Gateway(cfg, memory=True) as gw:
            gc = await Client.from_transport(await connect_in_process(gw.rpc, peer=_peer(2001)))
            r1 = (await gc.properties_read("up/mux-1", "unleased_tx")).observation
            r2 = (await gc.properties_read("up/mux-1", "unleased_tx")).observation
            assert r1.value == 3.3 and r2.age_ms is None
            await gc.close()
        await c1.close()
        await c2.close()
    finally:
        await srv.close()


async def test_py6_stop_bypasses_max_inflight_busy() -> None:
    pol = Policy({"op": {"uids": [os.getuid()], "scopes": ["read", "stop", "invoke:d/*"]}}, trust_same_uid=False)
    srv = DeviceServer("py6", policy=pol, store=None)
    dev = srv.device("d", name="D", summary="D", capabilities=["bhms.test"], resources=["d/axis"])
    gate = asyncio.Event()
    stopped = []

    @dev.on_stop
    async def _stop(ctx) -> None:
        stopped.append(ctx.reason)

    @dev.action(effect="reversible", idempotency="relative", max_duration_ms=5000, cancel="supported")
    async def block(ctx: ActionContext) -> None:
        await gate.wait()

    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(os.getuid())))
        sess = next(iter(srv.rpc.sessions))
        sess._max_inflight = 1
        t_req = asyncio.create_task(client.actions_invoke("d", "block", {}, wait_ms=5000))
        await asyncio.sleep(0.05)
        stop_res = await client.stop(scope="all", reason="e-stop", wait_ms=500)
        assert stop_res.stops[0].outcome == "confirmed"
        assert stopped == ["e-stop"]
        gate.set()
        await t_req
        await client.close()
    finally:
        gate.set()
        await srv.close()


async def test_py7_gateway_stop_aborts_queued_motions(tmp_path: Path) -> None:
    pol = Policy({"gw": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}}, trust_same_uid=True)
    leaf = DeviceServer("leaf-py7", policy=pol, store=None)
    dev = leaf.device("stage-1", name="Stage", summary="Stage", capabilities=["bhms.actuator"], resources=["stage-1/axis"])
    hold_slot = asyncio.Event()
    slot_entered = asyncio.Event()
    post_stop: list[float] = []
    stopped: list[int] = []

    @dev.on_stop
    async def _stop(reason: str | None = None) -> None:
        stopped.append(1)

    @dev.action(effect="reversible", idempotency="relative", max_duration_ms=5000, requires_lease=False)
    async def slow_op(ctx: ActionContext) -> None:
        slot_entered.set()
        await hold_slot.wait()

    @dev.action(effect="reversible", idempotency="relative", max_duration_ms=5000, requires_lease=False)
    async def move_axis(ctx: ActionContext, x_mm: Range(0, 100, unit="mm")) -> None:
        if stopped:
            post_stop.append(x_mm)

    await leaf.start()
    try:
        cfg = GatewayConfig(
            id="gw-py7", state_dir=tmp_path / "gw7", listen=(),
            principals={"op": {"uids": [2001], "scopes": ["admin"]}},
            trust_same_uid=False,
            upstreams=(UpstreamConfig(name="cell", connector=lambda: connect_in_process(leaf.rpc),
                                      max_inflight=1, queue_size=8),),
        )
        async with Gateway(cfg, memory=True) as gw:
            client = await Client.from_transport(await connect_in_process(gw.rpc, peer=_peer(2001)))
            op1 = asyncio.create_task(client.actions_invoke("cell/stage-1", "slow_op", {}, operation_key="k1", wait_ms=3000))
            await slot_entered.wait()
            op2 = asyncio.create_task(
                client.actions_invoke("cell/stage-1", "move_axis", {"x_mm": 75.0}, operation_key="k2", wait_ms=3000)
            )
            await asyncio.sleep(0.05)
            stop_res = await client.stop(scope="all", reason="e-stop", wait_ms=1000)
            assert stop_res.stops[0].outcome == "confirmed"
            hold_slot.set()
            with pytest.raises(BhmsError) as info:
                await op2
            assert info.value.may_have_acted is False
            assert post_stop == []
            await op1
            await client.close()
    finally:
        hold_slot.set()
        await leaf.close()


def test_store_probe_writable_and_cyclic_schema(tmp_path: Path) -> None:
    store = Store(tmp_path / "probe.sqlite3")
    try:
        store._sync_failure = OSError("transient disk error")
        assert store.probe_writable() is True
        assert store._sync_failure is None
    finally:
        store.close()

    py_cyc: dict[str, object] = {"type": "object"}
    py_cyc["additionalProperties"] = py_cyc
    collected = list(schema_module.iter_subschemas(py_cyc, "cyclic"))
    assert len(collected) >= 1


async def test_mcp_http_allows_reverse_proxy_host_with_token() -> None:
    pol = Policy({"op": {"uids": [os.getuid()], "scopes": ["admin"]}}, trust_same_uid=False)
    srv = DeviceServer("mcp-srv", policy=pol, store=None)
    srv.device("d", name="D", summary="D", capabilities=["bhms.test"], resources=["d/r"])
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc, peer=_peer(os.getuid())))
        bridge = AgentBridge(client)
        app, _ctx = http_app(build_server(bridge), host="127.0.0.1", token="secret-tok")
        if sdk_generation() < 2:
            sent = []

            async def receive() -> dict[str, object]:
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(msg: dict[str, object]) -> None:
                sent.append(msg)

            await app({
                "type": "http", "method": "GET", "path": "/mcp", "raw_path": b"/mcp", "query_string": b"",
                "headers": [(b"host", b"lab.example.com"), (b"authorization", b"Bearer wrong")],
                "scheme": "http", "server": ("127.0.0.1", 8080),
            }, receive, send)
            assert sent[0]["status"] == 401
        await bridge.aclose()
        await client.close()
    finally:
        await srv.close()
