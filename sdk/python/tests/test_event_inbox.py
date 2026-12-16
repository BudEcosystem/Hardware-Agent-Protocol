"""Recover one stream across cancellation, retirement of history, and a subscriber crossing into live delivery."""
import asyncio
import os
import sqlite3
import time
from types import SimpleNamespace

import pytest

from bhms import BhmsError, Policy
from bhms.bridges import AgentBridge, OperationJournal
from bhms.client import Client, EventGap, EventInbox
from bhms.protocol.lookup import LOOKUP_METHOD
from bhms.testing.conformance_device import build
from bhms.testing.memory import connect_in_process


def inbox(path, **overrides):
    fields = dict(consumer="inspection", device_id="axis-1", types=["device.fault", "device.degraded"])
    return EventInbox(path, **{**fields, **overrides})


@pytest.fixture
async def lab(tmp_path):
    server, sim = build(state_dir=str(tmp_path / "server"))
    async with server, await Client.from_transport(await connect_in_process(server.rpc), strict=True) as client:
        path = tmp_path / "inbox.sqlite"

        def emit(n, device="axis-1"):
            return server.events.append("device.fault", device_id=device, data={"sample": n})

        yield SimpleNamespace(server=server, sim=sim, client=client, path=path, emit=emit, inbox=inbox(path))


async def unexpected(delivery):
    raise AssertionError("unexpected event")


async def test_failed_handler_then_replay_uses_only_original_operation(lab, monkeypatch):
    lab.inbox.initialize(lab.client)
    assert not lab.path.stat().st_mode & 0o077
    with pytest.raises(FileExistsError):
        lab.inbox.initialize(lab.client)
    journal = OperationJournal.create(lab.path.with_name("ops.sqlite"), lab.client)
    lab.emit(1)
    calls = []
    send = lab.client.session.request

    async def trace(method, *args, **kwargs):
        calls.append(method)
        return await send(method, *args, **kwargs)

    monkeypatch.setattr(lab.client.session, "request", trace)
    results = []

    async def act(delivery):
        bridge = AgentBridge(lab.client, operation_journal=OperationJournal(lab.path.with_name("ops.sqlite")))
        try:
            key = delivery.operation_key("pulse")
            assert delivery.operation_key("second action") != key
            with pytest.raises(ValueError):
                delivery.operation_key("")
            result = await bridge.call("bhms_invoke", {"device_id": "axis-1", "action": "pulse",
                                                        "arguments": {"count": 2}, "operation_key": key})
            assert not result.is_error, result
            results.append((result.data["operation"]["operationId"], result.data["replayed"], delivery.redelivered))
            if len(results) == 1:
                raise RuntimeError("lost after effect")
        finally:
            await bridge.aclose()

    with pytest.raises(RuntimeError, match="lost after effect"):
        await lab.inbox.consume(lab.client, act)
    assert lab.sim.pulses == 2
    assert await inbox(lab.path).consume(lab.client, act, follow=False) == 1
    assert results == [(results[0][0], False, False), (results[0][0], True, True)]
    assert len(journal.keys()) == calls.count(LOOKUP_METHOD) == calls.count("actions/invoke") == 1
    assert lab.sim.pulses == 2
    assert await lab.inbox.consume(lab.client, unexpected, follow=False) == 0


async def test_retained_pages_then_new_event_during_subscribe_and_live_event(lab, monkeypatch):
    lab.server.max_page_size = 2
    first = lab.emit(0)
    lab.inbox.initialize(lab.client, after=first["cursor"])
    for n in range(1, 7):
        lab.emit(n)
        lab.emit(-n, "pump-1")
    seen = []
    keys = set()
    subscribe = lab.client.subscribe

    async def seam(**kwargs):
        lab.emit(7)
        live = await subscribe(**kwargs)
        lab.emit(8)
        return live

    async def collect(delivery):
        seen.append(delivery.event.data["sample"])
        keys.add(delivery.operation_key("record"))
        delivery.event.cursor = "altered-by-handler"

    monkeypatch.setattr(lab.client, "subscribe", seam)
    assert await lab.inbox.consume(lab.client, collect, limit=3) == 3
    async with asyncio.timeout(5):
        assert await inbox(lab.path).consume(lab.client, collect, limit=5) == 5
    assert seen == list(range(1, 9)) and len(keys) == 8
    assert await lab.inbox.consume(lab.client, unexpected, follow=False) == 0


async def test_exclusive_consumer_cancelled_in_handler_redelivers_original(lab):
    lab.inbox.initialize(lab.client)
    lab.emit(10)
    entered = asyncio.Event()
    seen = []

    async def hold(delivery):
        seen.append((delivery.event.data["sample"], delivery.redelivered))
        if not delivery.redelivered:
            delivery.event.data["sample"] = 11
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(lab.inbox.consume(lab.client, hold))
    try:
        await asyncio.wait_for(entered.wait(), 4)
        with pytest.raises(BhmsError) as err:
            await inbox(lab.path).consume(lab.client, unexpected, follow=False)
        assert err.value.bhms_code == "BUSY"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await lab.inbox.consume(lab.client, hold, follow=False) == 1
    assert seen == [(10, False), (10, True)]


async def test_pending_survives_source_pruning_but_the_gap_is_never_skipped(lab):
    lab.inbox.initialize(lab.client)
    seen = []

    async def handle(delivery):
        seen.append(delivery.event.data["sample"])
        if not delivery.redelivered:
            raise InterruptedError

    lab.emit(1)
    with pytest.raises(InterruptedError):
        await lab.inbox.consume(lab.client, handle)
    lab.emit(2)
    lab.server.store.prune_events(time.time_ns() + 1_000_000)
    lab.emit(3)
    for _ in range(2):
        with pytest.raises(EventGap):
            await lab.inbox.consume(lab.client, handle, follow=False)
    assert seen == [1, 1]


@pytest.mark.parametrize("field", ["consumer", "types", "device_id", "epoch", "principal", "scopes"])
async def test_changed_binding_cannot_consume_pending_work(lab, tmp_path, field):
    lab.inbox.initialize(lab.client)
    lab.emit(1)

    async def fail(delivery):
        raise InterruptedError

    with pytest.raises(InterruptedError):
        await lab.inbox.consume(lab.client, fail)
    if field in {"consumer", "types", "device_id"}:
        modified = inbox(lab.path, **{field: ["device.fault"] if field == "types" else "other"})
        with pytest.raises(BhmsError, match="another"):
            await modified.consume(lab.client, unexpected, follow=False)
    elif field == "epoch":
        other, _ = build(state_dir=str(tmp_path / "other"))
        async with other, await Client.from_transport(await connect_in_process(other.rpc)) as peer:
            with pytest.raises(BhmsError, match="another"):
                await lab.inbox.consume(peer, unexpected, follow=False)
    else:
        uid = os.getuid()
        principal = "someone" if field == "principal" else lab.client.server.principal.id
        scopes = ["admin"] if field == "principal" else ["read"]
        lab.server.set_policy(Policy({principal: {"uids": [uid], "scopes": scopes}}, trust_same_uid=False))
        with pytest.raises(BhmsError, match="another"):
            await lab.inbox.consume(lab.client, unexpected, follow=False)


@pytest.mark.parametrize("fault", ["gap", "refused", "filter", "id", "event-type", "device"])
async def test_reject_bad_ack_or_wrong_live_event(lab, monkeypatch, fault):
    lab.inbox.initialize(lab.client)
    subscribe = lab.client.subscribe

    async def inject(**kwargs):
        sub = await subscribe(**kwargs)
        ack = sub.acknowledged
        if fault == "gap":
            ack.events_gap = True
        if fault == "refused":
            ack.refused = [object()]
        if fault == "filter":
            ack.notifications.events.types = ["other"]
        if fault == "id":
            ack.meta.subscription_id = "different"
        lab.emit(1)
        return sub

    from bhms.client import Subscription
    original = Subscription.__anext__

    async def wrong(sub):
        note = await original(sub)
        if fault == "event-type":
            note.params.event.type = "other"
        elif fault == "device":
            note.params.event.device_id = "pump-1"
        return note

    monkeypatch.setattr(lab.client, "subscribe", inject)
    monkeypatch.setattr(Subscription, "__anext__", wrong)
    async with asyncio.timeout(4):
        with pytest.raises(EventGap if fault == "gap" else BhmsError):
            await lab.inbox.consume(lab.client, unexpected)
    received = []

    async def handle(delivery):
        received.append(delivery.event.data["sample"])

    assert await lab.inbox.consume(lab.client, handle, follow=False) == 1
    assert received == [1]


async def test_readiness_check_runs_after_binding_under_lock_before_redelivery(lab):
    lab.inbox.initialize(lab.client)
    lab.emit(1)
    seen = []

    async def interrupt(delivery):
        seen.append(delivery.redelivered)
        raise InterruptedError

    async def offline():
        seen.append("checked")
        with pytest.raises(BhmsError, match="another consumer"):
            await lab.inbox.consume(lab.client, unexpected, follow=False)
        raise RuntimeError("offline")

    with pytest.raises(InterruptedError):
        await lab.inbox.consume(lab.client, interrupt, follow=False)
    with pytest.raises(BhmsError, match="another server"):
        await inbox(lab.path, consumer="other").consume(lab.client, unexpected, follow=False, on_start=offline)
    with pytest.raises(RuntimeError, match="offline"):
        await lab.inbox.consume(lab.client, unexpected, follow=False, on_start=offline)
    with pytest.raises(InterruptedError):
        await lab.inbox.consume(lab.client, interrupt, follow=False)
    assert seen == [False, "checked", True]


@pytest.mark.parametrize("when", ["start", "empty", "retained", "handler"])
async def test_credential_change_mid_read_or_callback_cannot_advance_cursor(lab, monkeypatch, when):
    lab.inbox.initialize(lab.client)
    seen = []
    original = lab.server.policy
    read = lab.client.events_read

    def replace():
        lab.server.set_policy(Policy({"other": {"uids": [os.getuid()], "scopes": ["admin"]}}, trust_same_uid=False))

    async def page(**args):
        assert when != "start"
        result = await read(**args)
        if when != "handler":
            replace()
        return result

    async def record(delivery):
        seen.append(delivery.redelivered)
        if when == "handler":
            replace()

    if when != "empty":
        lab.emit(1)
    async def reassign():
        replace()

    monkeypatch.setattr(lab.client, "events_read", page)
    with pytest.raises(BhmsError, match="authority changed"):
        await lab.inbox.consume(lab.client, record, follow=False, on_start=reassign if when == "start" else None)
    assert seen == ([False] if when == "handler" else [])
    lab.server.set_policy(original)
    monkeypatch.setattr(lab.client, "events_read", read)
    if when == "empty":
        lab.emit(1)
    async def recovered(delivery):
        seen.append(delivery.redelivered)

    assert await lab.inbox.consume(lab.client, recovered, follow=False) == 1
    assert seen[-1] == (when == "handler")


async def test_missing_or_replaced_file_does_not_reset_progress(lab):
    with pytest.raises(FileNotFoundError):
        await lab.inbox.consume(lab.client, unexpected, follow=False)
    lab.inbox.initialize(lab.client)
    lab.emit(1)

    async def lose_file(delivery):
        lab.path.unlink()

    with pytest.raises(sqlite3.Error):
        await lab.inbox.consume(lab.client, lose_file, follow=False)
    assert not lab.path.exists()
