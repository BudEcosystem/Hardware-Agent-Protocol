"""Stop and durability ordering with real WAL files. There are no latency thresholds."""
import asyncio
from contextlib import asynccontextmanager

import pytest

from bhms import DeviceServer
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Principal
from bhms.runtime.leases import LeaseManager
from bhms.runtime.store import Store
from helpers.gateway_rig import gateway_policy
from helpers.wal import Pause
from test_program_continuity import connect, instrument, plan, step


@pytest.mark.parametrize("nth", [1, 2, 3, 4, 5, 6])
async def test_stop_during_program_barrier(tmp_path, monkeypatch, nth):
    # Admission / initial checkpoint / dispatch / first child / completed child / invalidate before cleanup.
    effects = []
    host = instrument(tmp_path, effects)
    lamp = host.devices["lamp"]

    @lamp.on_stop(evidence="reported", max_duration_ms=1000)
    def stop(ctx):
        effects.append("stop")

    program = plan(step(3), **{"finally": [step(0)]})
    async with host, await connect(host) as agent, await connect(host) as monitor:
        gate = Pause(monkeypatch, host.store, nth)
        request = dict(program=program, arguments={}, operation_key="measure", wait_ms=5000)
        task = asyncio.create_task(agent.programs_run(**request))
        try:
            await gate.wait()
            visible = (await monitor.operations_list()).operations
            if nth == 1:
                assert not visible
            if nth == 3:
                op, = visible
                assert op.state == (await monitor.operations_get(op.operation_id)).operation.state == "accepted"
            stopped, = (await monitor.stop("interrupted", device_ids=["lamp"])).stops
            assert stopped.outcome == "confirmed" and not gate.finished.is_set()
        finally:
            gate.resume.set()
        result = (await task).operation
        assert result.state == "canceled" and effects == ([3, "stop"] if nth >= 5 else ["stop"])
        again = await agent.programs_run(**request)
        assert again.replayed and again.operation.operation_id == result.operation_id
        assert again.operation.state == "canceled"
    async with instrument(tmp_path, effects) as restarted, await connect(restarted) as agent:
        assert (await agent.programs_run(**request)).operation.state == "canceled"
        assert effects == ([3, "stop"] if nth >= 5 else ["stop"])


@asynccontextmanager
async def bench(tmp_path, effects):
    server = DeviceServer("test", state_dir=tmp_path, policy=gateway_policy())
    first = server.device("meter", resources=["meter"])
    second = server.device("lamp", resources=["lamp"])
    first.report_alive()
    second.report_alive()

    @first.property(unit="1", evidence="simulated", read_effect="transaction")
    def sample() -> int:
        effects.append("sample")
        return 1

    @second.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    def expose(ctx):
        effects.append("expose")

    @first.on_stop(evidence="reported", max_duration_ms=500)
    def stop(ctx):
        effects.append("stop")

    @second.on_stop(evidence="reported", max_duration_ms=500)
    def stop_lamp(ctx):
        effects.append("lamp-stop")

    async with server:
        endpoint = f"unix:{tmp_path}/u.sock"
        await server.listen(endpoint)
        config = GatewayConfig(state_dir=tmp_path / "gw", upstreams=(
            UpstreamConfig(name="u", url=endpoint, max_inflight=1),))
        async with Gateway(config) as gateway:
            url = f"unix:{tmp_path}/g.sock"
            await gateway.listen(url)
            async with await Client.connect(url, strict=True) as client:
                yield gateway, client


async def test_transaction_waiting_for_an_upstream_slot_cannot_consume_after_stop(tmp_path):
    effects = []
    async with bench(tmp_path, effects) as (gateway, client):
        up = gateway.upstreams["u"]
        async with up._slots:
            task = asyncio.create_task(client.properties_read("u/meter", "sample", fresh=True))
            async with asyncio.timeout(3):
                while up._waiting_slot is None or up._waiting_slot.method != "properties/read":
                    await asyncio.sleep(.002)
            await client.stop("interrupt measurement", device_ids=["u/meter"])
        with pytest.raises(BhmsError) as exc:
            await task
        assert exc.value.bhms_code == "DEVICE_UNAVAILABLE" and not exc.value.may_have_acted
        assert effects == ["stop"]


@pytest.mark.parametrize("stopped", ["u/lamp", "u/meter"])
async def test_same_key_waiter_cannot_start_a_new_command_after_stop(tmp_path, monkeypatch, stopped):
    effects = []
    async with bench(tmp_path, effects) as (gateway, client):
        gate = Pause(monkeypatch, gateway.store)
        request = dict(device_id="u/lamp", action="expose", arguments={}, operation_key="one", wait_ms=3000)
        first = asyncio.create_task(client.actions_invoke(**request))
        try:
            await gate.wait()
            retry = asyncio.create_task(client.actions_invoke(**request))
            async with asyncio.timeout(2):
                while not any(count == 2 for _, count in gateway.journal._admissions.values()):
                    await asyncio.sleep(.002)
            outcome, = (await client.stop("interrupt exposure", device_ids=[stopped], wait_ms=500)).stops
            assert outcome.outcome == "confirmed" and not gate.finished.is_set()
        finally:
            gate.resume.set()
        results = await asyncio.gather(first, retry, return_exceptions=True)
        if stopped == "u/lamp":
            assert effects == ["lamp-stop"]
            assert all(isinstance(r, BhmsError) and r.bhms_code == "DEVICE_UNAVAILABLE" and not r.may_have_acted
                       for r in results)
            assert not (await client.operations_list()).operations
            # With neither request admitted, a later explicit command is a new decision.
            assert (await client.actions_invoke(**request)).operation.state == "completed"
            assert effects == ["lamp-stop", "expose"]
        else:
            assert effects == ["stop", "expose"]
            assert [r.replayed for r in results] == [False, True]
            assert results[0].operation.operation_id == results[1].operation.operation_id


async def test_stop_must_freeze_cross_device_sequence_before_awaiting_fanout(tmp_path, monkeypatch):
    effects = []
    async with bench(tmp_path, effects) as (gateway, client):
        program = plan({"kind": "read", "deviceId": "u/meter", "property": "sample", "fresh": True,
                        "saveAs": "n"}, {"kind": "invoke", "deviceId": "u/lamp", "action": "expose", "arguments": {}})
        # The second device is already awaiting the pending-forward barrier. Hold the gateway
        # just after its stop reaches the first device, before it can start bookkeeping.
        gate = Pause(monkeypatch, gateway.store, 6)
        handover = gateway.router._handed_over
        reached, settle = asyncio.Event(), asyncio.Event()

        async def pause(calls, queued):
            await handover(calls, queued)
            await asyncio.gather(*calls.values())
            reached.set()
            await settle.wait()

        monkeypatch.setattr(gateway.router, "_handed_over", pause)
        task = asyncio.create_task(client.programs_run(arguments={}, program=program, wait_ms=5000))
        try:
            await gate.wait()
            request = asyncio.create_task(client.stop("interrupt", device_ids=["u/meter"]))
            await asyncio.wait_for(reached.wait(), 2)
            assert effects == ["sample", "stop"] and not gate.finished.is_set()
            gate.resume.set()
            result = (await task).operation
            assert result.state == "canceled"
        finally:
            settle.set()
            gate.resume.set()
        assert (await request).stops[0].outcome == "confirmed"
        assert effects == ["sample", "stop"]


@pytest.mark.parametrize("event", ["stop", "policy", "cancel", "unrelated"])
async def test_no_grant_before_sync_and_no_reissue_on_restart(tmp_path, monkeypatch, event):
    db = tmp_path / "s.sqlite3"
    store = Store(db, async_sync=True)
    user = Principal("alice", ("lease",))
    manager = LeaseManager(store, resources=lambda: {"one", "two", "three"})
    try:
        before = await manager.acquire(user, ["three"], 5000)
        gate = Pause(monkeypatch, store)
        task = asyncio.create_task(manager.acquire(user, ["one", "two"], 5000))
        try:
            await gate.wait()
            assert manager.active() == [before]
            with pytest.raises(BhmsError) as exc:
                await manager.acquire(user, ["one"], 5000)
            assert exc.value.bhms_code == "LEASE_CONFLICT"
            if event == "stop":
                manager.revoke_covering(["two"])
            if event == "policy":
                manager.revoke_principal(user.id)
            if event == "cancel":
                task.cancel()
            manager.revoke_covering(["three"])
            revoked = manager._highest["three"]
            assert revoked > before.fence and not gate.finished.is_set()
        finally:
            gate.resume.set()
        if event == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await task
        elif event == "unrelated":
            grant = await task
            assert grant.fence > revoked
            manager.release(user, grant.lease_id)
        else:
            with pytest.raises(BhmsError) as exc:
                await task
            assert exc.value.bhms_code == "FENCED"
        assert not manager.active()
        after = await manager.acquire(user, ["one"], 5000)
        assert after.fence > revoked
        manager.revoke_covering(["one"])
        highest = manager._highest["one"]
        assert after.fence < highest <= store.counter("fence")
    finally:
        manager.close()
        store.close()
    store = Store(db, async_sync=True)
    manager = LeaseManager(store, resources=lambda: {"one"})
    try:
        assert (await manager.acquire(user, ["one"], 5000)).fence > highest
    finally:
        manager.close()
        store.close()


@pytest.mark.parametrize("event", ["stop", "policy"])
async def test_waiter_cannot_become_active_after_interruption(tmp_path, event):
    store = Store(tmp_path / "s.sqlite3", async_sync=True)
    manager = LeaseManager(store, resources=lambda: {"meter", "dial"})
    operator, observer = Principal("alice", ("lease",)), Principal("bob", ("lease",))
    try:
        lease = await manager.acquire(operator, ["meter"], 5000)
        child = manager.delegate(operator, lease.lease_id, observer.id)
        waiting = asyncio.create_task(manager.acquire(observer, ["meter", "dial"], 5000, wait_ms=3000))
        await asyncio.sleep(0)
        assert manager.queue_depth == 1
        if event == "stop":
            manager.revoke_covering(["meter"])
        else:
            manager.revoke_principal(observer.id)
            assert manager.check(operator, lease.lease_id, ["meter"]) is lease
            manager.release(operator, lease.lease_id)
        assert child.state == "revoked"
        with pytest.raises(BhmsError) as exc:
            await asyncio.wait_for(waiting, 1)
        assert exc.value.bhms_code == "FENCED"
        assert manager.queue_depth == 0 and not manager.active()
        next_lease = await manager.acquire(operator, ["meter", "dial"], 5000)
        assert lease.fence < next_lease.fence <= store.counter("fence")
    finally:
        manager.close()
        store.close()


async def test_direct_instrument_stop_interrupts_a_pending_gateway_forward(tmp_path, monkeypatch):
    effects = []
    async with bench(tmp_path, effects) as (gateway, client), await Client.connect(f"unix:{tmp_path}/u.sock") as operator:
        gate = Pause(monkeypatch, gateway.store)
        request = dict(device_id="u/lamp", action="expose", arguments={}, operation_key="pending", wait_ms=3000)
        pending = asyncio.create_task(client.actions_invoke(**request))
        try:
            await gate.wait()
            async with await client.subscribe(events={"types": ["stop"]}) as sub:
                await operator.stop("independent stop", device_ids=["lamp"])
                event = (await asyncio.wait_for(anext(sub), 2)).params.event
                assert event.device_id == "u/lamp"
        finally:
            gate.resume.set()
        result, = await asyncio.gather(pending, return_exceptions=True)
        assert effects == ["lamp-stop"]
        assert isinstance(result, BhmsError) and not result.may_have_acted
        assert (await client.actions_invoke(**request)).operation.state == "completed"
        assert effects == ["lamp-stop", "expose"]
