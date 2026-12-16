"""Restart, identity and admission tests for the gateway's optional WSS discovery extension."""

import asyncio
import json
import os
import ssl
import sys
from types import SimpleNamespace

import pytest

from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import ConfigError, Gateway, GatewayConfig, load_config
from bhms.gateway.upstreams import Upstream
from bhms.protocol.errors import BhmsError
from bhms.runtime.auth_enterprise import generate_test_mtls_pki
from bhms.runtime.authority import Policy, token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.runtime.store import StoreError
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process
from bhms.transport.stdio import spawn_stdio

COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"
LIST = DISCOVERY_EXT_ID + "/candidates/list"
REMOVE = DISCOVERY_EXT_ID + "/upstreams/remove"


@pytest.fixture
async def bench(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    monkeypatch.delenv("BHMS_GATEWAY_STATE_DIR", raising=False)
    pki = generate_test_mtls_pki(tmp_path / "pki")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki["server_cert"], pki["server_key"])
    token = "test-bench-local-credential"
    pin = pki["server_spki"]
    state = SimpleNamespace(pin=pin, count=0, consumed=0, token=token, started=asyncio.Event(), gate=asyncio.Event(),
                            config=tmp_path / "gateway.toml", registry=tmp_path / "servers.json")
    policy = Policy({"bridge": {"gateway": True, "tokens": [token_digest(token)], "scopes": ["admin"]}},
                    trust_same_uid=False)

    async def serve(name, port=0):
        server = DeviceServer(name, state_dir=tmp_path / name, policy=policy)
        dev = server.device("probe", resources=["probe"])
        dev.report_alive()

        @dev.property(unit="Cel", evidence="simulated")
        def temperature() -> float:
            return 24.5

        @dev.property(unit="1", evidence="reported", read_effect="transaction", resources=["probe"])
        def next_sample() -> int:
            state.consumed += 1
            return state.consumed

        @dev.action(effect="reversible", idempotency="absolute", resources=["probe"], max_duration_ms=30000)
        async def sample(ctx):
            state.count += 1
            state.started.set()
            await state.gate.wait()
            return {}

        listener = await server.listen(f"wss://127.0.0.1:{port}", ssl=context)
        state.server, state.port = server, listener.address[1]

    state.serve = serve
    await serve("meter")
    try:
        state.url = f"wss://127.0.0.1:{state.port}"
        state.registry.write_text(json.dumps({"servers": [{"id": "bench", "spkiFingerprint": pin, "url": state.url}]}))
        (tmp_path / "secret").write_text(token)
        state.config.write_text(f'''[gateway]
listen = ["stdio"]
state_dir = "gw"
[discovery]
registry = "servers.json"
ca_file = "{pki['ca_cert']}"
usb_serial_dir = "empty"
[[discovery.credentials]]
spki = "{pin}"
token_file = "secret"
''')
        state.load = lambda: Gateway(load_config(state.config))
        state.params = {"candidateId": "bench", "upstreamName": "lab", "trustTier": "guest-read",
                        "expectedFingerprint": pin, "remember": True}
        yield state
    finally:
        state.gate.set()
        await state.server.close()


async def approve(client, params, **overrides):
    form = await client.request(COMMISSION, params)
    assert form["resultType"] == "input_required"
    response = {"requestState": form["elicitation"]["requestState"], "action": "accept",
                "data": {"approved": True, "confirm_fingerprint": params["expectedFingerprint"]}}
    return await client.request(COMMISSION, {**params, **overrides, "_meta": {ELICITATION_META_KEY: response}})


async def local(gw):
    return await Client.from_transport(await connect_in_process(gw.rpc))


async def test_approved_guest_survives_process_kill_and_removal_sticks(bench):
    async def launch():
        return await spawn_stdio([sys.executable, "-m", "bhms.gateway", str(bench.config)], env=dict(os.environ))

    transport = await launch()
    async with await Client.from_transport(transport, timeout=12) as client:
        assert not (await client.devices_list()).devices
        with pytest.raises(BhmsError) as drift:
            await approve(client, {**bench.params, "remember": False}, remember=True)
        assert drift.value.bhms_code == "PRECONDITION_FAILED"
        assert (await approve(client, bench.params))["candidate"]["remembered"]
        transport.process.kill()
        await asyncio.wait_for(transport.process.wait(), 5)
    async with await Client.from_transport(await launch(), timeout=12) as client:
        assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["trustTier"] == "guest-read" and candidate["remembered"]
        assert bench.token not in str(candidate)
        with pytest.raises(BhmsError) as denied:
            await client.actions_invoke("lab/probe", "sample", {})
        assert denied.value.bhms_code == "UNAUTHORIZED" and bench.count == 0
        with pytest.raises(BhmsError) as denied:
            await client.properties_read("lab/probe", "next_sample", fresh=True)
        assert denied.value.bhms_code == "UNAUTHORIZED" and bench.consumed == 0
        assert (await client.request(REMOVE, {"upstreamName": "lab"}))["removed"]
    async with bench.load() as gw:
        assert not gw.catalog and not gw.store.meta_prefix("discovery:mount:")
        assert gw.store.meta_get("discovery:spki:bench") == bench.pin
        assert bench.token not in str(gw.store.meta_prefix("discovery:"))
        assert bench.token not in repr(gw.config)


async def test_interrupted_operation_reconciles_after_two_restarts(bench):
    params = {**bench.params, "trustTier": "commissioned-bounded"}
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, params)
        op = (await client.actions_invoke("lab/probe", "sample", {}, operation_key="one")).operation
        await asyncio.wait_for(bench.started.wait(), 5)
        assert bench.count == 1
        assert bench.token not in str(gw.store.meta_prefix("discovery:"))
    original = bench.config.read_text()
    bench.config.write_text(original.split("[[discovery.credentials]]")[0])
    async with bench.load() as gw, await local(gw) as client:
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["status"] == "suspended" and "credential" in candidate["restoreError"]
        assert not gw.catalog and not gw.upstreams
        assert (await client.operations_get(op.operation_id)).operation.state == "unknown"
        assert (await client.operations_wait(op.operation_id, 100)).operation.state == "unknown"
        await asyncio.sleep(0.6)
        assert not gw.router._reconciler.done()
    bench.config.write_text(original)
    bench.gate.set()
    async with bench.load() as gw, await local(gw) as client:
        async with asyncio.timeout(8):
            while (await client.operations_get(op.operation_id)).operation.state != "completed":
                await asyncio.sleep(0.05)
        again = await client.actions_invoke("lab/probe", "sample", {}, operation_key="one")
        assert again.replayed and again.operation.operation_id == op.operation_id
        assert bench.count == 1


async def test_offline_reconnect_rechecks_the_server_identity(bench):
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, bench.params)
    await bench.server.close()
    async with bench.load() as gw, await local(gw) as client:
        assert not gw.catalog and not gw.upstreams["lab"].available
        await bench.serve("different", bench.port)
        async with asyncio.timeout(6):
            while "server name changed" not in gw.upstreams["lab"].cause:
                await asyncio.sleep(0.02)
        assert not gw.catalog
        await bench.server.close()
        await bench.serve("meter", bench.port)
        async with asyncio.timeout(8):
            while not gw.upstreams["lab"].available:
                await asyncio.sleep(0.05)
        assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5


@pytest.mark.parametrize("incident", ["live", "offline", "pruned"])
async def test_same_address_replacement_cannot_use_an_existing_approval(bench, incident):
    params = {**bench.params, "trustTier": "commissioned-bounded"}
    bench.gate.set()
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, params)
        grant = gw.upstreams["lab"].commissioned_identity
        if incident == "live":
            await client.streams_open("lab/probe", "trace")
            bench.server.events.append("device.replaced", device_id="probe")
            async with asyncio.timeout(4):
                while gw.upstreams["lab"].available:
                    await asyncio.sleep(.01)
            assert not gw.router._stream_routes()
    if incident != "live":
        bench.server.events.append("device.replaced", device_id="probe")
        if incident == "pruned":
            assert bench.server.store.prune_events(2**63 - 1) > 0
    async with bench.load() as gw, await local(gw) as client:
        with pytest.raises(BhmsError):
            await client.actions_invoke("lab/probe", "sample", {}, operation_key="stale", wait_ms=1000)
        assert bench.count == 0
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["status"] == "suspended" and not gw.catalog
    async with bench.load() as gw, await local(gw) as client:
        assert not gw.upstreams and not gw.catalog
        assert await gw.remove_upstream("lab")
        await approve(client, params)
        assert grant != gw.upstreams["lab"].commissioned_identity
        op = await client.actions_invoke("lab/probe", "sample", {}, operation_key="new", wait_ms=1000)
        assert op.operation.state == "completed" and bench.count == 1


async def test_fixed_mount_checks_journal_epoch_even_with_the_same_key_and_name(bench, tmp_path):
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, bench.params)
        initial = gw.upstreams["lab"].epoch
    await bench.server.close()
    (tmp_path / "meter").rename(tmp_path / "original")
    await bench.serve("meter", bench.port)
    async with bench.load() as gw, await local(gw) as client:
        assert not gw.catalog and not gw.upstreams["lab"].available
        await bench.server.close()
        (tmp_path / "meter").rename(tmp_path / "replacement")
        (tmp_path / "original").rename(tmp_path / "meter")
        await bench.serve("meter", bench.port)
        async with asyncio.timeout(8):
            while not gw.upstreams["lab"].available:
                await asyncio.sleep(.02)
        assert gw.upstreams["lab"].epoch == initial
        assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5


@pytest.mark.parametrize("incident", ["swap", "pruned", "inventory"])
async def test_inspected_instrument_cannot_change_while_awaiting_approval(bench, incident):
    async with bench.load() as gw, await local(gw) as client:
        async def inspect():
            return await client.request(DISCOVERY_EXT_ID + "/candidates/inspect", {"candidateId": "bench"})

        assert len((await inspect())["devices"]) == 1
        if incident == "inventory":
            bench.server.device("second").report_alive()
            bench.server.max_page_size = 1
        else:
            bench.server.events.append("device.replaced", device_id="probe")
            if incident == "pruned":
                assert bench.server.store.prune_events(2**63 - 1) > 0
        with pytest.raises(BhmsError):
            await approve(client, bench.params)
        assert not gw.catalog and not gw.upstreams
        devices = (await inspect())["devices"]
        assert len(devices) == (2 if incident == "inventory" else 1)
        assert (await approve(client, bench.params))["commissioned"]
        assert len(gw.catalog) == len(devices)


async def test_replacement_between_history_and_live_subscription_never_goes_online(bench, monkeypatch):
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, bench.params)
    original = Client.events_read
    inserted = False

    async def race(self, *args, **kwargs):
        nonlocal inserted
        page = await original(self, *args, **kwargs)
        if kwargs.get("types") == ["device.replaced"] and not inserted:
            inserted = True
            bench.server.events.append("device.replaced", device_id="probe")
        return page

    monkeypatch.setattr(Client, "events_read", race)
    async with bench.load() as gw:
        assert inserted and gw.upstreams["lab"].connections == 0
        assert not gw.catalog and gw.discovery.candidates["bench"].status == "suspended"


async def test_registry_candidate_survives_restarting_a_suspended_gateway_object(bench):
    gw = bench.load()
    async with gw, await local(gw) as client:
        await approve(client, bench.params)
        bench.server.events.append("device.replaced", device_id="probe")
        async with asyncio.timeout(4):
            while gw.discovery.candidates["bench"].status != "suspended":
                await asyncio.sleep(.01)
    async with gw, await local(gw) as client:
        assert not gw.upstreams and not gw.catalog
        assert await gw.remove_upstream("lab")
        assert (await approve(client, bench.params))["commissioned"]


async def test_initial_baseline_skips_unrelated_history_after_last_replacement(bench, monkeypatch):
    bench.server.events.append("device.replaced", device_id="probe")
    bench.server.events.append("device.fault", device_id="probe", data={"code": "PREDATES_APPROVAL"})
    original = Client.events_read

    async def last_matching_cursor(self, *args, **kwargs):
        page = await original(self, *args, **kwargs)
        if kwargs.get("types") == ["device.replaced"] and page.events:
            # A filtered server may report the last matching event instead of the log head.
            return page.model_copy(update={"cursor": page.events[-1].cursor})
        return page

    monkeypatch.setattr(Client, "events_read", last_matching_cursor)
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, bench.params)
        marker = bench.server.events.append("device.fault", device_id="probe", data={"code": "AFTER_APPROVAL"})
        async with asyncio.timeout(4):
            while gw.upstreams["lab"].event_cursor != marker["cursor"]:
                await asyncio.sleep(.01)
        page = await client.events_read(types=["device.fault"])
        assert [e.data["code"] for e in page.events] == ["AFTER_APPROVAL"]


async def test_legacy_fixed_grant_needs_review_before_trusting_current_inventory(bench):
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, bench.params)
        key = "discovery:mount:v1:bench"
        row = json.loads(gw.store.meta_get(key))
        for field in ("binding", "grant", "followAddress"):
            del row[field]
        gw.store.meta_set(key, json.dumps(row), barrier=True)
    async with bench.load() as gw, await local(gw) as client:
        assert not gw.upstreams and not gw.catalog
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["status"] == "suspended" and "predates" in candidate["restoreError"]
        assert await gw.remove_upstream("lab")
        await approve(client, bench.params)
        assert gw.upstreams["lab"].available


@pytest.mark.parametrize("prune", [False, True])
async def test_reapproval_after_removal_never_transfers_an_unknown_command(bench, monkeypatch, prune):
    params = {**bench.params, "trustTier": "commissioned-bounded"}
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, params)
        op = (await client.actions_invoke("lab/probe", "sample", {}, operation_key="one")).operation
        await asyncio.wait_for(bench.started.wait(), 4)
        assert await gw.remove_upstream("lab")
        bench.gate.set()
        bench.server.events.append("device.replaced", device_id="probe")
        if prune:
            bench.server.store.prune_events(2**63 - 1)
        calls = []
        send = Upstream.call

        async def observe(self, method, *args, **kwargs):
            calls.append(method)
            return await send(self, method, *args, **kwargs)

        monkeypatch.setattr(Upstream, "call", observe)
        await approve(client, params)
        assert (await client.operations_get(op.operation_id)).operation.state == "unknown"
        await client.operations_cancel(op.operation_id)
        async with asyncio.timeout(3):
            while op.operation_id not in gw.router._retry_at:
                await asyncio.sleep(.01)
        assert "events/read" in calls
        assert not set(calls) & {"operations/get", "operations/cancel", "actions/invoke"}
        assert bench.count == 1


async def test_registry_drift_and_failed_journal_never_publish_a_device(bench, monkeypatch):
    async with bench.load() as gw, await local(gw) as client:
        saved = gw.store.meta_set_many

        def fail_mount(items, **kwargs):
            if any(k.startswith("discovery:mount:") for k in items):
                assert not gw.catalog
                raise StoreError("simulated write failure")
            return saved(items, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(gw.store, "meta_set_many", fail_mount)
            with pytest.raises(BhmsError) as failure:
                await approve(client, bench.params)
            assert failure.value.bhms_code == "BUSY"
        assert not gw.upstreams and not gw.catalog and not gw.store.meta_prefix("discovery:")
        await approve(client, bench.params)
        assert gw.catalog
    bench.registry.write_text(json.dumps({"servers": [{"id": "bench", "spkiFingerprint": bench.pin,
                                                        "url": bench.url + "/bhms"}]}))
    async with bench.load() as gw, await local(gw) as client:
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["status"] == "suspended" and not gw.upstreams
        assert await gw.remove_upstream("lab")
    async with bench.load() as gw:
        assert not gw.upstreams and gw.discovery.candidates["bench"].status == "quarantined"


def test_discovery_config_refuses_untrusted_credential_forms(monkeypatch):
    pin = "sha256:" + "a" * 64
    monkeypatch.setenv("SENSOR_TEST_TOKEN", "test-secret")
    item = {"spki": pin, "token_env": "SENSOR_TEST_TOKEN"}
    config = GatewayConfig.from_dict({"discovery": {"credentials": [item]}})
    assert config.discovery.tokens_by_spki[pin] == "test-secret"
    assert "test-secret" not in repr(config)
    for bad in ({"enable_udp_mdns": "false"}, {"credentials": [item, item]},
                {"credentials": [{**item, "token_file": "file"}]},
                {"credentials": [{"spki": pin, "token": "inline"}]}):
        with pytest.raises(ConfigError):
            GatewayConfig.from_dict({"discovery": bad})


async def test_detach_distinguishes_dispatched_work_from_queued_calls(bench, monkeypatch):
    """Hold one real upstream reply after dispatch and leave a second request waiting for a slot."""
    params = {**bench.params, "trustTier": "commissioned-bounded"}
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, params)
        up = gw.upstreams["lab"]
        send = up._send
        received = asyncio.Event()
        gate = asyncio.Event()

        async def delayed(peer, method, *args, **kwargs):
            result = await send(peer, method, *args, **kwargs)
            if method == "actions/invoke":
                received.set()
                await gate.wait()
            return result

        monkeypatch.setattr(up, "_send", delayed)
        up._slots = asyncio.Semaphore(0)
        pending = []

        async def queue(key):
            task = asyncio.create_task(client.actions_invoke("lab/probe", "sample", {}, operation_key=key))
            pending.append(task)
            async with asyncio.timeout(5):
                while up._waiting_slot is None:
                    if task.done():
                        await task
                        pytest.fail("expected a queued command")
                    await asyncio.sleep(0.01)
            return task

        try:
            sent = await queue("dispatched")
            up._slots.release()
            await asyncio.wait_for(received.wait(), 5)
            await asyncio.wait_for(bench.started.wait(), 5)
            waiting = await queue("waiting")
            assert (await client.request(REMOVE, {"upstreamName": "lab"}))["removed"]
            with pytest.raises(BhmsError) as refused:
                await asyncio.wait_for(waiting, 2)
            assert refused.value.bhms_code == "DEVICE_UNAVAILABLE" and not refused.value.may_have_acted
            op = (await asyncio.wait_for(sent, 2)).operation
            assert op.state == "unknown" and bench.count == 1
            bench.gate.set()
            await approve(client, params)
            async with asyncio.timeout(6):
                while (await client.operations_get(op.operation_id)).operation.state != "completed":
                    await asyncio.sleep(0.05)
            assert bench.count == 1
        finally:
            gate.set()
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)


async def test_replacement_cannot_receive_previous_instruments_work(bench, monkeypatch):
    """Reusing a namespace and a certificate does not transfer operation ownership to a new server."""
    params = {**bench.params, "trustTier": "commissioned-bounded"}
    async with bench.load() as gw, await local(gw) as client:
        await approve(client, params)
        original = (await client.actions_invoke("lab/probe", "sample", {}, operation_key="owned")).operation
        await asyncio.wait_for(bench.started.wait(), 5)
        assert await gw.remove_upstream("lab")
        assert (await client.operations_get(original.operation_id)).operation.state == "unknown"
        bench.gate.set()
        await bench.server.close()
        await bench.serve("standby", bench.port)
        await approve(client, params)
        replacement = gw.upstreams["lab"]
        requests = []
        send = replacement.call

        async def record(method, *args, **kwargs):
            requests.append(method)
            return await send(method, *args, **kwargs)

        monkeypatch.setattr(replacement, "call", record)
        assert (await client.properties_read("lab/probe", "temperature")).observation.value == 24.5
        assert (await client.operations_get(original.operation_id)).operation.state == "unknown"
        await client.operations_cancel(original.operation_id)
        assert "properties/read" in requests
        assert not set(requests) & {"operations/get", "operations/cancel", "actions/invoke"}
        assert bench.count == 1


async def test_session_only_approval_and_failed_removal(bench, monkeypatch):
    async with bench.load() as gw, await local(gw) as client:
        result = await approve(client, {**bench.params, "remember": False})
        assert not result["candidate"].get("remembered") and gw.catalog
    async with bench.load() as gw, await local(gw) as client:
        assert not gw.catalog
        await approve(client, bench.params)

        def fail_remove(key):
            raise StoreError("simulated storage fault")

        with monkeypatch.context() as patch:
            patch.setattr(gw.store, "meta_delete", fail_remove)
            with pytest.raises(BhmsError) as err:
                await client.request(REMOVE, {"upstreamName": "lab"})
            assert err.value.bhms_code == "BUSY"
        assert gw.store.meta_prefix("discovery:mount:") and "lab/probe" in gw.catalog
        assert await gw.remove_upstream("lab")
        assert not gw.store.meta_prefix("discovery:mount:") and not gw.catalog
