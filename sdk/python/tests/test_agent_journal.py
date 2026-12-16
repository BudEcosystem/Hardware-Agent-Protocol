"""A restarted agent may learn about its earlier action without sending that action again."""
import asyncio
import os
import sqlite3
from types import SimpleNamespace

import pytest

from bhms import Policy
from bhms.bridges import AgentBridge, OperationJournal
from bhms.bridges import journal as module
from bhms.client import Client
from bhms.protocol import schema
from bhms.protocol.errors import BhmsError
from bhms.protocol.lookup import LOOKUP_EXTENSION, LOOKUP_METHOD
from bhms.testing.conformance_device import build
from bhms.testing.memory import connect_in_process

PULSE = {"device_id": "axis-1", "action": "pulse", "arguments": {"count": 2}, "operation_key": "exposure"}


async def connect(server):
    return await Client.from_transport(await connect_in_process(server.rpc), strict=True)


@pytest.fixture
async def rig(tmp_path):
    server, sim = build(state_dir=str(tmp_path / "server"))
    path = tmp_path / "agent.sqlite"
    async with server, await connect(server) as client:
        journal = OperationJournal.create(path, client)
        bridge = AgentBridge(client, operation_journal=journal)
        try:
            yield SimpleNamespace(host=server, sim=sim, path=path, journal=journal, bridge=bridge, client=client)
        finally:
            await bridge.aclose()


def trace(client, monkeypatch):
    requests = []
    send = client.session.request

    async def track(method, params, **kwargs):
        requests.append((method, params))
        return await send(method, params, **kwargs)

    monkeypatch.setattr(client.session, "request", track)
    return requests


async def test_restart_uses_only_read_only_lookup_and_checks_intent(rig, monkeypatch):
    first = await rig.bridge.call("bhms_invoke", PULSE)
    assert not first.is_error and not first.data["replayed"]
    assert rig.journal.keys() == ["exposure"] and not rig.path.stat().st_mode & 0o077
    assert b'"count"' not in rig.path.read_bytes()
    with pytest.raises(FileExistsError):
        OperationJournal.create(rig.path, rig.client)
    async with await connect(rig.host) as client:
        bridge = AgentBridge(client, operation_journal=OperationJournal(rig.path))
        requests = trace(client, monkeypatch)
        try:
            for tool, args in [("bhms_invoke", {**PULSE, "wait_ms": 0}),
                               ("bhms_operation", {"operation_key": "exposure"})]:
                result = await bridge.call(tool, args)
                assert not result.is_error, result.summary
                assert result.data["operation"]["operationId"] == first.data["operation"]["operationId"]
                if tool == "bhms_invoke":
                    schema.validate("ActionsInvokeResult", result.data)
                    assert result.data["replayed"]
            for overrides in ({"arguments": {"count": 3}}, {"deadline_ms": 500}):
                result = await bridge.call("bhms_invoke", {**PULSE, **overrides})
                assert result.error["bhmsCode"] == "KEY_CONFLICT"
            reads = [payload for method, payload in requests if method == LOOKUP_METHOD]
            assert len(reads) == 2 and all(r["requestDigest"] == first.data["operation"]["requestDigest"] for r in reads)
            assert not any(method == "actions/invoke" for method, _ in requests)
            assert rig.sim.pulses == 2
        finally:
            await bridge.aclose()


async def test_no_invented_key_no_preview_record_and_no_record_for_invalid_input(rig):
    for extra in ({"dry_run": True}, {"arguments": {"count": 200}}):
        await rig.bridge.call("bhms_invoke", {**PULSE, **extra})
    assert rig.sim.pulses == 0
    reply = await rig.bridge.call("bhms_invoke", {k: v for k, v in PULSE.items() if k != "operation_key"})
    assert reply.data["operation"]["keyOrigin"] == "server" and "not retry-safe" in reply.summary
    assert rig.journal.keys() == []


@pytest.mark.parametrize("change", ["epoch", "principal"])
async def test_no_request_to_a_different_journal(rig, tmp_path, monkeypatch, change):
    assert not (await rig.bridge.call("bhms_invoke", PULSE)).is_error
    server, sim = build(state_dir=str(tmp_path / "other"))
    async with server:
        if change == "principal":
            rig.host.set_policy(Policy({"other": {"uids": [os.getuid()], "scopes": ["admin"]}}, trust_same_uid=False))
        async with await connect(server if change == "epoch" else rig.host) as client:
            requests = trace(client, monkeypatch)
            bridge = AgentBridge(client, operation_journal=OperationJournal(rig.path))
            try:
                for tool, args in (("bhms_invoke", PULSE), ("bhms_operation", {"operation_key": "exposure"})):
                    result = await bridge.call(tool, args)
                    assert result.error["bhmsCode"] == "STALE" and result.error["mayHaveActed"], result
                assert requests == [] and rig.sim.pulses == 2 and sim.pulses == 0
            finally:
                await bridge.aclose()


@pytest.mark.parametrize("change", ["rollback", "expired", "shorter", "longer"])
async def test_retention_checks_the_shorter_window_and_rejects_clock_rollback(rig, monkeypatch, change):
    start = 1_800_000_000_000_000_000
    clock = SimpleNamespace(time_ns=lambda: start)
    monkeypatch.setattr(module, "time", clock)
    assert not (await rig.bridge.call("bhms_invoke", PULSE)).is_error
    cap = rig.client.server.capabilities.operations
    delta = cap.key_retention_s * 1_000_000_000
    if change == "rollback":
        delta = -1
    elif change == "shorter":
        cap.key_retention_s = 86400
        delta = 86400 * 1_000_000_000
    elif change == "longer":
        cap.key_retention_s *= 2
    clock.time_ns = lambda: start + delta
    requests = trace(rig.client, monkeypatch)
    result = await rig.bridge.call("bhms_invoke", PULSE)
    assert result.error["bhmsCode"] == "STALE" and result.error["mayHaveActed"]
    assert requests == [] and rig.sim.pulses == 2


async def test_interrupt_before_send_never_reuses_an_uncertain_reservation(rig, monkeypatch):
    send = rig.client.actions_invoke

    async def interrupted(*args, **kw):
        assert OperationJournal(rig.path).keys() == ["exposure"]
        raise asyncio.CancelledError()

    monkeypatch.setattr(rig.client, "actions_invoke", interrupted)
    with pytest.raises(asyncio.CancelledError):
        await rig.bridge.call("bhms_invoke", PULSE)
    monkeypatch.setattr(rig.client, "actions_invoke", send)
    result = await rig.bridge.call("bhms_invoke", PULSE)
    assert result.error["bhmsCode"] == "STALE" and result.error["mayHaveActed"]
    assert rig.sim.pulses == 0


async def test_competing_bridges_never_send_the_same_key_twice(rig, monkeypatch):
    requests = trace(rig.client, monkeypatch)
    sibling = AgentBridge(rig.client, operation_journal=OperationJournal(rig.path))
    try:
        results = await asyncio.gather(*(b.call("bhms_invoke", PULSE) for b in [rig.bridge, sibling] * 4))
        assert sum(not r.is_error and not r.data["replayed"] for r in results) == 1
        assert all(not r.is_error or r.error["mayHaveActed"] for r in results)
        assert sum(m == "actions/invoke" for m, _ in requests) == 1 and rig.sim.pulses == 2
    finally:
        await sibling.aclose()


async def test_journal_loss_fails_closed_without_disabling_stop(rig):
    rig.path.unlink()
    with pytest.raises(sqlite3.Error):
        OperationJournal(rig.path)
    result = await rig.bridge.call("bhms_invoke", PULSE)
    assert result.error["bhmsCode"] == "STALE" and not rig.path.exists() and rig.sim.pulses == 0
    stop = await rig.bridge.call("bhms_stop", {"device_ids": ["axis-1"], "reason": "test"})
    assert stop.data["stops"]


@pytest.mark.parametrize("capability", ["durable", "lookup", "bindIdentity"])
async def test_unsupported_peers_cannot_be_enrolled(rig, capability):
    caps = rig.client.server.capabilities
    if capability == "durable":
        caps.operations.durable = False
    else:
        caps.extensions[LOOKUP_EXTENSION][capability] = False
    with pytest.raises(BhmsError, match="operation journaling"):
        OperationJournal.create(rig.path.with_name("not-created"), rig.client)


async def test_auto_lease_retries_inside_one_reservation_and_replay_acquires_nothing(rig):
    request = {"device_id": "pump-1", "action": "dispense", "arguments": {"volume": 10}, "operation_key": "one"}
    first = await rig.bridge.call("bhms_invoke", request)
    again = await rig.bridge.call("bhms_invoke", request)
    assert not first.is_error and again.data["replayed"], (first, again)
    assert rig.bridge.stats.leases_acquired == rig.bridge.stats.leases_released == 1
    assert rig.journal.keys() == ["one"] and rig.sim.volume == 10


async def test_inline_program_can_be_recovered_by_digest(rig):
    program = {"bhmsProgram": "2026-11-13", "name": "measure", "description": "One observation.",
               "input": {"type": "object", "additionalProperties": False, "properties": {}},
               "maxDurationMs": 5000, "steps": [
                   {"kind": "invoke", "deviceId": "axis-1", "action": "pulse", "arguments": {"count": 1}}]}
    digest = (await rig.client.programs_register(program)).info.digest
    first = await rig.bridge.call("bhms_run_program", {"program": program, "operation_key": "measure"})
    replay = await rig.bridge.call("bhms_run_program", {"program_digest": digest, "operation_key": "measure"})
    assert not first.is_error and replay.data["replayed"], (first, replay)
    assert first.data["operation"]["operationId"] == replay.data["operation"]["operationId"]
    assert rig.sim.pulses == 1


@pytest.mark.parametrize("fault", ["miss", "bad-digest", "interrupted", "wrong-id"])
async def test_a_failed_lookup_or_wait_keeps_the_original_outcome_uncertain(rig, monkeypatch, fault):
    assert not (await rig.bridge.call("bhms_invoke", PULSE)).is_error
    send = rig.client.session.request

    async def lose(method, params, **kwargs):
        if method == LOOKUP_METHOD:
            if fault == "miss":
                return {"found": False, "resultType": "complete"}
            if fault == "interrupted":
                raise ConnectionError("lost after lookup")
            result = await send(method, params, **kwargs)
            if fault == "bad-digest":
                result["operation"]["requestDigest"] = "sha256:" + "0" * 64
            if fault == "wrong-id":
                for key in ("result", "history", "evidence"):
                    result["operation"].pop(key, None)
                result["operation"].update(state="running", effect="none")
            return result
        if method == "operations/wait":
            result = await send(method, params, **kwargs)
            result["operation"]["operationId"] = "other-op"
            return result
        raise AssertionError(method)

    monkeypatch.setattr(rig.client.session, "request", lose)
    result = await rig.bridge.call("bhms_operation", {"operation_key": "exposure", "wait_ms": 500})
    assert result.is_error and result.error["mayHaveActed"] and result.error["retry"] == "after-reconcile", result
    if fault == "wrong-id":
        assert "different operation" in result.error["message"]
    assert rig.sim.pulses == 2


@pytest.mark.parametrize("wait_ms", [0, 500])
@pytest.mark.parametrize("fault", ["interrupted", "wrong-id"])
async def test_uncertain_lookup_by_id_cannot_clear_a_previous_effect(rig, monkeypatch, wait_ms, fault):
    reply = await rig.bridge.call("bhms_invoke", PULSE)
    original = reply.data["operation"]["operationId"]
    send = rig.client.session.request

    async def lose(method, params, **kwargs):
        assert method == ("operations/wait" if wait_ms else "operations/get")
        if fault == "interrupted":
            raise ConnectionError("offline")
        result = await send(method, params, **kwargs)
        result["operation"]["operationId"] = "other-op"
        return result

    monkeypatch.setattr(rig.client.session, "request", lose)
    result = await rig.bridge.call("bhms_operation", {"operation_id": original, "wait_ms": wait_ms})
    assert result.error["mayHaveActed"] and result.error["retry"] == "after-reconcile"
    assert rig.sim.pulses == 2


@pytest.mark.parametrize("changed_at", ["actions/invoke", LOOKUP_METHOD, "operations/wait", "operations/get"])
async def test_changing_epoch_while_waiting_for_the_reply_keeps_the_outcome_uncertain(rig, monkeypatch, changed_at):
    if changed_at != "actions/invoke":
        first = await rig.bridge.call("bhms_invoke", PULSE)
        op_id = first.data["operation"]["operationId"]
    send = rig.client.session.request
    calls = []

    async def intercept(method, params, **kwargs):
        calls.append(method)
        result = await send(method, params, **kwargs)
        if method == changed_at:
            rig.client.server.epoch = "replacement"
        return result

    monkeypatch.setattr(rig.client.session, "request", intercept)
    if changed_at == "actions/invoke":
        reply = await rig.bridge.call("bhms_invoke", {"device_id": "pump-1", "action": "dispense",
                                                      "arguments": {"volume": 10}, "operation_key": "one"})
    elif changed_at == LOOKUP_METHOD:
        reply = await rig.bridge.call("bhms_operation", {"operation_key": PULSE["operation_key"]})
    else:
        reply = await rig.bridge.call("bhms_operation", {"operation_id": op_id,
                                                         "wait_ms": 0 if changed_at == "operations/get" else 500})
    assert changed_at in calls and "leases/release" not in calls
    assert reply.is_error and reply.error["bhmsCode"] == "STALE" and reply.error["mayHaveActed"]


@pytest.mark.parametrize("field,bad", [
    ("operationId", "other-op"), ("operationKey", "wrong"), ("requestDigest", "sha256:" + "0" * 64),
    ("keyOrigin", "server"), (None, None),
])
async def test_background_wait_cannot_release_a_running_commands_lease_on_a_mismatched_reply(rig, monkeypatch, field, bad):
    client = rig.client
    await client.request("x-conformance/inject", {"fault": "hang_next"})
    answered = asyncio.Event()
    send = client.session.request
    releases = []

    async def intercept(method, params, **kwargs):
        if method == "leases/release":
            releases.append(params["leaseId"])
        if method == "operations/wait":
            result = await send("operations/get", {"operationId": params["operationId"], "_meta": params["_meta"]})
            op = result["operation"]
            op.pop("history", None)
            op.update(state="completed", effect="unverified", result={})
            if field:
                op[field] = bad
            answered.set()
            return result
        return await send(method, params, **kwargs)

    monkeypatch.setattr(client.session, "request", intercept)
    reply = await rig.bridge.call("bhms_invoke", {"device_id": "pump-1", "action": "dispense",
                                                 "arguments": {"volume": 10}, "operation_key": "hang", "wait_ms": 10})
    op = reply.data["operation"]
    try:
        assert op["state"] in ("accepted", "dispatching", "running")
        watcher = rig.bridge._held[op["leaseId"]].task
        await asyncio.wait_for(answered.wait(), 2)
        await asyncio.wait_for(watcher, 2)
        assert releases == ([] if field else [op["leaseId"]])
        held = [lease.lease_id for lease in (await client.leases_list()).leases]
        assert (op["leaseId"] in held) == bool(field)
    finally:
        await client.operations_cancel(op["operationId"])


async def test_keyed_sample_series_recovered_without_consuming_another_value(rig, monkeypatch):
    series = {"bhmsProgram": "2027-01-15", "name": "series", "description": "Sample a queue.",
              "input": {"type": "object", "additionalProperties": False, "properties": {}},
              "maxDurationMs": 5000, "steps": [
                  {"kind": "read", "deviceId": "axis-1", "property": "fifo", "challenge": f"nonce-{i}",
                   "saveAs": f"r{i}"} for i in range(3)],
              "output": {f"r{i}": "${r" + str(i) + "}" for i in range(3)}}
    result = await rig.bridge.call("bhms_run_program", {"program": series, "arguments": {}, "operation_key": "batch"})
    assert not result.is_error, result.summary
    original = result.data["operation"]
    assert original["state"] == "completed" and original["effect"] == "none"
    async with await connect(rig.host) as client:
        bridge = AgentBridge(client, operation_journal=OperationJournal(rig.path))
        sent = trace(client, monkeypatch)
        try:
            saved = await bridge.call("bhms_operation", {"operation_key": "batch"})
            assert not saved.is_error
            op = saved.data["operation"]
            assert [method for method, _ in sent] == [LOOKUP_METHOD]
            assert op["result"] == original["result"] and op["operationId"] == original["operationId"]
            assert rig.sim.fifo_reads == 3
            for i in range(3):
                obs = op["result"][f"r{i}"]
                assert obs["value"] == i + 1 and obs["challenge"] == f"nonce-{i}"
            assert "action effect none" in result.summary and "action effect none" in saved.summary
            grammar = await bridge.call("bhms_describe", {"topic": "program-grammar"})
            assert '"challenge":str?' in grammar.data["text"]
        finally:
            await bridge.aclose()
