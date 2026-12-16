"""Preview and operator tools must preserve the device's evidence and resources."""

import asyncio
import os

import pytest
from helpers.gateway_rig import TOKENS, gateway_policy, principals, rig

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy
from bhms.server import DeviceServer
from bhms.server.decorators import Range
from bhms.testing.memory import connect_in_process


@pytest.mark.parametrize(("name", "args"), [
    ("bhms_read", {"properties": ["ok"], "fresh": "yes"}),
    ("bhms_read", {"properties": ["ok"], "lease_id": "from-model"}),
    ("bhms_read", {"properties": ["ok"], "property": "ok"}),
    ("bhms_read", {"properties": ["ok", "not a name"]}),
    ("bhms_read", {"properties": ["ok"] * 65}),
    ("bhms_read", {"properties": ["ok"], "challenge": ""}),
    ("bhms_read", {"property": "ok", "dry_run": True}),
    ("bhms_describe", {"sections": "one"}),
    ("bhms_invoke", {"action": "set", "arguments": {}, "dry_run": 0}),
    ("bhms_invoke", {"action": "set", "arguments": {}, "dry_run": None}),
    ("bhms_invoke", {"action": "set", "arguments": {}, "deadline_ms": -1}),
    ("bhms_run_program", {"program_digest": "sha256:" + "a" * 64, "dry_run": True}),
])
async def test_bad_extended_input_never_dispatches(name, args):
    class NoRequests:
        server = None

        def __getattr__(self, field):
            pytest.fail(f"unexpected client access {field}")

    if name != "bhms_run_program":
        args = {"device_id": "sensor", **args}
    answer = await AgentBridge(NoRequests()).call(name, args)
    assert answer.error["bhmsCode"] == "INVALID_ARGUMENT"
    assert answer.error["mayHaveActed"] is False


@pytest.mark.parametrize("gateway", [True, False])
async def test_budgeted_preview_has_no_charge_and_honors_verification(gateway, tmp_path):
    budget = {"id": "pulses", "action": "*/axis-1/pulse" if gateway else "axis-1/pulse",
              "quantity": "/count", "unit": "1", "total": 5}

    async def check(client, device):
        args = {"count": 4}
        for _ in range(2):
            preview = await client.actions_dry_run(device, "pulse", args)
            assert preview["projectedCharges"] == [{"budgetId": "pulses", "amount": 4}]
        with pytest.raises(BhmsError) as unknown:
            await client.actions_dry_run(device, "nonexistent", {})
        assert unknown.value.bhms_code == "UNKNOWN_ACTION"
        with pytest.raises(BhmsError) as unverified:
            await client.actions_dry_run(device, "pulse", args, require={"effect": "verified"})
        assert unverified.value.bhms_code == "UNSUPPORTED"
        bridge = AgentBridge(client)
        result = await bridge.call("bhms_invoke", {"device_id": device, "action": "pulse", "arguments": args,
                                                    "dry_run": True, "require_verified": True})
        assert result.is_error and result.error["bhmsCode"] == "UNSUPPORTED"
        assert (await client.discover()).principal.budgets[0].remaining == 5
        assert (await client.actions_invoke(device, "pulse", args, wait_ms=2000)).operation.state == "completed"
        assert (await client.discover()).principal.budgets[0].remaining == 1
        with pytest.raises(BhmsError) as exceeded:
            await client.actions_dry_run(device, "pulse", args)
        assert exceeded.value.bhms_code == "OUT_OF_RANGE"

    if gateway:
        doc = principals()
        doc["agent-b"]["budgets"] = [budget]
        async with rig(tmp_path, names=("a",), conformance=True, principals_doc=doc) as r:
            before = r.axes["a"].counter
            await check(await r.client(token=TOKENS["agent-b"]), "a/axis-1")
            assert r.axes["a"].counter == before + 1
        return

    server = DeviceServer("meter", store=None, policy=Policy({"worker": {
        "uids": [os.getuid()], "scopes": ["read", "invoke:axis-1/pulse"], "budgets": [budget],
    }}))
    dev = server.device("axis-1", resources=["output"])
    dev.report_alive()
    events = []

    @dev.action(effect="reversible", idempotency="relative", max_duration_ms=1000)
    async def pulse(ctx, count: Range(1, 10, unit="1", integer=True)):
        events.append(count)
        return {}

    await server.start()
    try:
        async with await Client.from_transport(await connect_in_process(server.rpc)) as client:
            await check(client, "axis-1")
            assert events == [4]
    finally:
        await server.close()


async def test_preflight_does_not_consume_transaction_and_partial_batch_is_not_replayed():
    server = DeviceServer("counter", store=None)
    dev = server.device("meter", resources=["fifo"])
    dev.report_alive()
    samples = []

    @dev.property(unit="1", evidence="reported", read_effect="transaction", resources=["fifo"])
    def sample() -> int:
        samples.append(1)
        return len(samples)

    @dev.property(unit="1", evidence="reported", read_effect="transaction", resources=["fifo"], requires_lease=True)
    def locked() -> int:
        pytest.fail("reading locked needs a lease")

    @dev.action(effect="reversible", idempotency="absolute", max_duration_ms=1000, requires_fresh={"sample": 5000})
    async def mark(ctx):
        pytest.fail("a preview must never execute mark")

    await server.start()
    try:
        async with await Client.from_transport(await connect_in_process(server.rpc)) as client:
            with pytest.raises(BhmsError) as stale:
                await client.actions_dry_run("meter", "mark", {})
            assert stale.value.bhms_code == "STALE" and not samples
            await check_batch(client, "meter", samples)
            assert (await client.actions_dry_run("meter", "mark", {}))["admitted"]
            assert len(samples) == 2
        up = UpstreamConfig(name="rack", connector=lambda: connect_in_process(server.rpc))
        async with Gateway(GatewayConfig(upstreams=(up,)), memory=True) as gw:
            async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
                with pytest.raises(BhmsError) as stale:
                    await client.actions_dry_run("rack/meter", "mark", {})
                assert stale.value.bhms_code == "STALE" and stale.value.field == "requiresFresh[0]"
                assert len(samples) == 2
                await check_batch(client, "rack/meter", samples)
                assert (await client.actions_dry_run("rack/meter", "mark", {}))["admitted"]
                assert len(samples) == 4
    finally:
        await server.close()


async def check_batch(client, device_id, samples):
    before = len(samples)
    bridge = AgentBridge(client)
    args = {"device_id": device_id, "fresh": True}
    missing = await bridge.call("bhms_read", {**args, "properties": ["sample", "missing"]})
    assert missing.is_error and len(samples) == before
    partial = await bridge.call("bhms_read", {**args, "properties": ["sample", "locked"]})
    assert partial.error["bhmsCode"] == "LEASE_REQUIRED" and len(samples) == before + 1
    assert partial.error["mayHaveActed"] is True and partial.error["retry"] == "never"
    duplicate = await bridge.call("bhms_read", {**args, "properties": ["sample", "sample"]})
    assert not duplicate.is_error and len(samples) == before + 2


async def test_batch_lease_only_covers_the_transaction_resource(tmp_path):
    async with rig(tmp_path, names=("a",), conformance=True) as r:
        client = await r.client()
        lease = (await client.leases_acquire(["a/axis-1/motion"], 5000)).lease
        try:
            result = await client.properties_read_batch("a/axis-1", ["fifo", "counter", "fifo"],
                                                        fresh=True, lease_id=lease.lease_id)
            assert result["observations"]["fifo"]["value"] == 1
            assert result["observations"]["counter"]["value"] == 0
        finally:
            await client.leases_release(lease.lease_id)


@pytest.mark.parametrize("mode", ["per_property", "omitted", "lost"])
async def test_partial_peer_result_keeps_samples_and_never_replays(mode):
    calls = []

    class Peer:
        server = None

        async def request(self, method, params):
            calls.append((method, params["properties"]))
            if mode == "lost":
                raise ConnectionError("peer closed")
            result = {"resultType": "complete", "observations": {"sample": {"value": 7}}}
            if mode == "per_property":
                result["errors"] = {"locked": {"bhmsCode": "LEASE_REQUIRED"}}
            return result

    answer = await AgentBridge(Peer()).call("bhms_read", {
        "device_id": "meter", "fresh": True, "properties": ["sample", "sample", "locked"],
    })
    assert calls == [("properties/read", ["sample", "locked"])]
    assert answer.is_error
    if mode == "lost":
        assert answer.error["mayHaveActed"] and answer.error["retry"] == "never"
    else:
        assert "Incomplete" in answer.summary
        assert answer.data["observations"]["sample"]["value"] == 7
        assert ("errors" in answer.data) == (mode == "per_property")


@pytest.mark.parametrize("slow_journal", [False, True])
async def test_gateway_preview_and_dispatch_require_another_devices_observation(monkeypatch, slow_journal):
    server = DeviceServer("bench", store=None, policy=gateway_policy())
    meter = server.device("meter", resources=["channel"])
    meter.property(name="level", schema=Range(0, 100, unit="1"), evidence="measured")
    meter.report_alive()
    stage = server.device("stage", resources=["axis"])
    stage.report_alive()
    marks = []

    @stage.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    def mark(ctx):
        marks.append(1)
        return {}

    await server.start()
    try:
        # Emulate a peer that delegates a second device's freshness check to its gateway.
        desc = {k: v for k, v in stage.description().items() if k not in ("digest", "actions")}
        need = {"deviceId": "meter", "property": "level", "maxAgeMs": 200 if slow_journal else 5000}
        desc["actions"] = {"mark": {**stage.description()["actions"]["mark"], "requiresFresh": [need]}}
        desc["digest"] = digest(desc)
        monkeypatch.setattr(stage, "description", lambda: desc)
        up = UpstreamConfig(name="rack", connector=lambda: connect_in_process(server.rpc))
        async with Gateway(GatewayConfig(upstreams=(up,)), memory=True) as gw:
            async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
                served = await client.request("devices/describe", {"deviceId": "rack/stage"})
                req = served["description"]["actions"]["mark"]["requiresFresh"][0]
                assert req["deviceId"] == "rack/meter"
                for call in (client.actions_dry_run, client.actions_invoke):
                    with pytest.raises(BhmsError) as stale:
                        await call("rack/stage", "mark", {})
                    assert stale.value.bhms_code == "STALE" and stale.value.field == "requiresFresh[0]"
                await meter.publish("level", 15)
                assert (await client.actions_dry_run("rack/stage", "mark", {}))["admitted"]
                assert not marks
                if slow_journal:
                    write = gw.journal.pending_put

                    async def delayed(*args, **kw):
                        await write(*args, **kw)
                        await asyncio.sleep(.26)

                    monkeypatch.setattr(gw.journal, "pending_put", delayed)
                    with pytest.raises(BhmsError) as expired:
                        await client.actions_invoke("rack/stage", "mark", {}, operation_key="one", wait_ms=1500)
                    assert expired.value.bhms_code == "STALE" and expired.value.field == "requiresFresh[0]"
                    assert not expired.value.may_have_acted and not marks
                    monkeypatch.setattr(gw.journal, "pending_put", write)
                    await meter.publish("level", 16)
                op = (await client.actions_invoke("rack/stage", "mark", {}, operation_key="one", wait_ms=1500)).operation
                assert op.state == "completed" and marks == [1]
    finally:
        await server.close()


async def test_bridge_does_not_claim_a_preview_was_harmless_if_a_peer_returns_an_operation(tmp_path, monkeypatch):
    async with rig(tmp_path, names=("a",), conformance=True) as r:
        client = await r.client()
        bridge = AgentBridge(client)
        await bridge.description("a/axis-1")

        async def broken_peer(method, params):
            assert method == "actions/invoke" and params["dryRun"]
            return {"resultType": "complete", "operation": {"operationId": "unexpected"}}

        monkeypatch.setattr(client, "request", broken_peer)
        answer = await bridge.call("bhms_invoke", {"device_id": "a/axis-1", "action": "pulse",
                                                   "arguments": {"count": 1}, "dry_run": True})
        assert answer.is_error and answer.error["mayHaveActed"] and answer.error["retry"] == "never"
        assert answer.error["operationId"] == "unexpected"


async def test_client_never_sends_a_preview_on_a_legacy_session(tmp_path, monkeypatch):
    async with rig(tmp_path, names=("a",)) as r:
        connection = await connect_in_process(r.servers["a"].rpc)
        async with await Client.from_transport(connection, versions=("2026-12-15",)) as client:
            async def unexpected_request(*args, **kwargs):
                pytest.fail("preview reached a legacy peer")

            monkeypatch.setattr(client.session, "request", unexpected_request)
            with pytest.raises(BhmsError) as error:
                await client.actions_dry_run("axis-1", "pulse", {"count": 1})
            assert error.value.bhms_code == "UNSUPPORTED" and not error.value.may_have_acted


async def test_operator_bridge_resolves_unknown_with_recorded_basis(tmp_path):
    async with rig(tmp_path, names=("a",)) as r:
        agent = await r.client()
        admin = await r.client(token=TOKENS["admin"])
        op = (await agent.actions_invoke("a/axis-1", "explode", {}, wait_ms=2000)).operation
        assert op.state == "unknown"
        args = {"operation_id": op.operation_id, "outcome": "failed"}
        resolver = AgentBridge(admin, resolve_tool=True)
        assert (await resolver.call("bhms_resolve", args)).is_error
        args["note"] = "Operator reviewed the independent bench log and found the run interrupted"
        denied = await AgentBridge(agent, resolve_tool=True).call("bhms_resolve", args)
        assert denied.error["bhmsCode"] == "UNAUTHORIZED"
        resolved = await resolver.call("bhms_resolve", args)
        assert resolved.data and resolved.data["operation"]["state"] == "failed"
        assert resolved.data["operation"]["effect"] == "unknown"
        history = resolved.data["operation"]["history"]
        assert any(args["note"] in mark.get("operator", {}).get("basis", "") for mark in history)


async def test_bridge_legacy_passive_batch_accounts_for_later_members(monkeypatch):
    from bhms.testing import connect

    server = DeviceServer("bench", store=None)
    meter = server.device("meter")
    calls = []

    @meter.property(unit="1", evidence="simulated")
    def first() -> int:
        calls.append("first")
        return 1

    @meter.property(unit="1", evidence="simulated")
    def second() -> int:
        calls.append("second")
        return 2

    async with connect(server) as client:
        request, read = client.request, client.properties_read

        async def legacy(method, params, **kw):
            if method == "properties/read" and "properties" in params:
                raise BhmsError("UNSUPPORTED", "single property only")
            return await request(method, params, **kw)

        async def delayed(device, name, **kw):
            if name == "second":
                await asyncio.sleep(.110)
            return await read(device, name, **kw)

        monkeypatch.setattr(client, "request", legacy)
        monkeypatch.setattr(client, "properties_read", delayed)
        bridge = AgentBridge(client)
        args = {"device_id": "meter", "properties": ["first", "second"], "fresh": True}
        ok = await bridge.call("bhms_read", args)
        assert not ok.is_error and ok.data["observations"]["first"]["ageMs"] >= 100
        refused = await bridge.call("bhms_read", {**args, "max_age_ms": 60})
        assert refused.error["bhmsCode"] == "STALE" and refused.error["mayHaveActed"] is False
        assert calls == ["first", "second"] * 2
