"""Durable opt-in programs must retain their admitted authority, time limit and equipment."""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.runtime.authority import Policy
from bhms.server import DeviceServer, Range
from bhms.testing.memory import connect_in_process


def operator(limit=20):
    return {"agent": {"uids": [os.getuid()], "scopes": ["read", "programs:run", "invoke:*/*", "lease", "stop:lamp"],
                      "budgets": [{"id": "light", "action": "*/set_level", "quantity": "/value", "unit": "1",
                                   "total": limit}]}}


def instrument(path, log, *, limit=20, extra=False, bridge=False):
    principals = operator(limit)
    if bridge:
        principals = {"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}}
    srv = DeviceServer("light", state_dir=path, policy=Policy(principals, trust_same_uid=False))
    lamp = srv.device("lamp", resources=["led"])
    lamp.report_alive()

    @lamp.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    async def set_level(ctx, value: Range(0, 10, unit="1")):
        log.append(value)
        return {}

    if extra:
        @lamp.property(unit="1", evidence="simulated")
        def revision() -> int:
            return 2
    return srv


async def connect(host):
    return await Client.from_transport(await connect_in_process(host.rpc), strict=True)


def step(value, device="lamp"):
    return {"kind": "invoke", "deviceId": device, "action": "set_level", "arguments": {"value": value}}


def plan(*steps, **kw):
    return {"bhmsProgram": "2026-12-15", "name": "cycle", "description": "Optical calibration sequence",
            "input": {"type": "object", "additionalProperties": False, "properties": {}},
            "resumable": True, "maxDurationMs": 10000, "steps": list(steps), **kw}


PAUSE = {"kind": "sleep", "durationMs": 350}


async def pause(host, client, program, *, lease=None, key="resume"):
    op = (await client.programs_run(arguments={}, program=program, operation_key=key, wait_ms=0,
                                    lease_id=lease)).operation
    async with asyncio.timeout(4):
        while True:
            data = json.loads(host.store.meta_get("prog-ckpt:" + op.operation_id) or "{}")
            if "0" in data.get("completedPaths", []):
                return op.operation_id
            await asyncio.sleep(.005)


@pytest.mark.parametrize("incident", ["same", "budget", "missing", "broken", "lease", "contract", "expired", "authority"])
async def test_restart_keeps_original_limits_and_handles_unusable_checkpoint(tmp_path, incident, monkeypatch):
    log = []
    limit = 5 if incident == "budget" else 20
    program = plan(step(3), PAUSE, step(4))
    async with instrument(tmp_path, log, limit=limit) as host, await connect(host) as client:
        lease = (await client.leases_acquire(["led"], 5000)).lease.lease_id if incident == "lease" else None
        uid = await pause(host, client, program, lease=lease)
        key = "prog-ckpt:" + uid
        if incident == "missing":
            host.store.meta_delete(key)
        elif incident == "broken":
            host.store.meta_set(key, "{")
        elif incident == "authority":
            rec = host.journal.get(uid)
            host.journal.mark_private(rec, programAuthority={**rec.private["programAuthority"], "budgets": []})
    assert log == [3]
    if incident == "expired":
        from bhms.runtime import programs
        now = programs.now_ns
        monkeypatch.setattr(programs, "now_ns", lambda: now() + 11_000_000_000)
    async with instrument(tmp_path, log, limit=limit, extra=incident == "contract") as host, await connect(host) as client:
        result = (await client.operations_wait(uid, 1500)).operation
        assert result.state == ("completed" if incident == "same" else "failed"), result
        assert log == ([3, 4] if incident == "same" else [3])
        if incident == "budget":
            assert result.error.bhms_code == "OUT_OF_RANGE"
        assert not host.store.meta_get("prog-ckpt:" + uid)
        assert (await client.programs_run(program=program, arguments={}, operation_key="resume")).replayed


@pytest.mark.parametrize("incident", ["same", "budget", "missing", "replacement", "live", "offline", "gap"])
async def test_gateway_program_cannot_cross_upstream_journals(tmp_path, incident):
    log = []
    first = instrument(tmp_path / "a", log, bridge=True)
    second = instrument(tmp_path / "b", log, bridge=True)

    def gateway(peer):
        mounts = () if peer is None else (UpstreamConfig(name="a", connector=lambda: connect_in_process(peer.rpc)),)
        return Gateway(GatewayConfig(state_dir=tmp_path / "gw", upstreams=mounts,
                                     principals=operator(5 if incident == "budget" else 20)))

    async with first, second:
        program = plan(step(3, "a/lamp"), PAUSE, step(4, "a/lamp"))
        async with gateway(first) as host, await connect(host) as client:
            uid = await pause(host, client, program)
            if incident == "live":
                first.events.append("device.replaced", device_id="lamp")
                result = (await client.operations_wait(uid, 1500)).operation
                assert result.state == "canceled"
                assert log == [3]
                return
        if incident in {"offline", "gap"}:
            first.events.append("device.replaced", device_id="lamp")
            if incident == "gap":
                assert first.store.prune_events(2**63 - 1) > 0
        peer = {"replacement": second, "missing": None}.get(incident, first)
        async with gateway(peer) as host, await connect(host) as client:
            result = (await client.operations_wait(uid, 1500)).operation
            assert result.state == ("completed" if incident == "same" else "failed"), result
            assert log == ([3, 4] if incident == "same" else [3])
            assert not host.store.meta_get("prog-ckpt:" + uid)


@pytest.mark.parametrize("incident", ["failure", "cancel", "stop", "cleanup", "cleanup_timeout", "shutdown", "uncheckpointed"])
async def test_branch_and_cleanup_effects_are_accounted_for(tmp_path, incident, monkeypatch):
    log = []
    failed = {"kind": "assert", "predicate": {"op": "eq", "left": 1, "right": 2}, "message": "invalid reference"}
    delay = {"kind": "sleep", "durationMs": 90}
    if incident == "failure":
        program = plan({"kind": "parallel", "branches": [[delay, step(9)], [failed]]}, **{"finally": [step(0)]})
    elif incident in ("cancel", "stop"):
        program = plan({"kind": "parallel", "branches": [[PAUSE, step(9)], [delay]]}, **{"finally": [step(0)]})
    elif incident == "cleanup":
        program = plan(step(1), **{"finally": [failed]})
    elif incident == "cleanup_timeout":
        program = plan(step(1), **{"finally": [delay, step(0)], "cleanupDurationMs": 30})
    elif incident == "uncheckpointed":
        program = plan(step(1), step(2), PAUSE, step(9))
    else:
        program = plan(step(1), PAUSE, step(2), **{"finally": [step(0)]})
    async with instrument(tmp_path, log) as host, await connect(host) as client:
        if incident == "uncheckpointed":
            save = host.programs._save_checkpoint
            monkeypatch.setattr(host.programs, "_save_checkpoint", lambda run: save(run) if run.done < 2 else None)
        rec = (await client.programs_run(program=program, arguments={}, operation_key="parallel", wait_ms=0)).operation
        uid = rec.operation_id
        async with asyncio.timeout(3):
            while host.journal.get(uid).state == "accepted":
                await asyncio.sleep(.005)
            if incident in ("shutdown", "uncheckpointed"):
                while len(log) < (2 if incident == "uncheckpointed" else 1):
                    await asyncio.sleep(.005)
                await asyncio.sleep(.04)
        if incident == "cancel":
            await client.operations_cancel(uid)
        if incident == "stop":
            await client.stop(device_ids=["lamp"], reason="end trial", wait_ms=500)
        if incident not in ("shutdown", "uncheckpointed"):
            result = (await client.operations_wait(uid, 2000)).operation
            await asyncio.sleep(.15)
            assert 9 not in log
            assert result.state == ("canceled" if incident in ("cancel", "stop") else "failed")
            if incident == "stop":
                assert log == []
            elif incident in ("cancel", "failure"):
                assert log == [0]
            else:
                assert log == [1]
            return
    assert log == ([1] if incident == "shutdown" else [1, 2])
    async with instrument(tmp_path, log) as host, await connect(host) as client:
        result = (await client.operations_wait(uid, 2000)).operation
        assert result.state == ("completed" if incident == "shutdown" else "failed")
        assert log == ([1, 2, 0] if incident == "shutdown" else [1, 2])


async def test_repeat_break_decision_survives_restart(tmp_path):
    log = []
    repeat = {"kind": "repeat", "times": 3, "as": "i", "steps": [
        step(1), {"kind": "breakIf", "predicate": {"op": "eq", "left": "${i}", "right": 0}},
    ]}
    async with instrument(tmp_path, log) as host, await connect(host) as client:
        uid = await pause(host, client, plan(step(2), repeat, PAUSE, step(3)))
        async with asyncio.timeout(2):
            while "1/0/1" not in json.loads(host.store.meta_get("prog-ckpt:" + uid))["completedPaths"]:
                await asyncio.sleep(.005)
    assert log == [2, 1]
    async with instrument(tmp_path, log) as host, await connect(host) as client:
        result = (await client.operations_wait(uid, 2000)).operation
        assert result.state == "completed"
        assert log == [2, 1, 3]

@pytest.mark.parametrize("nth", [1, 2])
async def test_checkpoint_failure_terminates_operation(tmp_path, nth, monkeypatch):
    from bhms.runtime.store import StoreError

    log = []
    async with instrument(tmp_path, log) as host, await connect(host) as client:
        save = host.store.meta_set
        count = 0

        def write(key, value, **kw):
            nonlocal count
            if key.startswith("prog-ckpt:") and value:
                count += 1
                if count == nth:
                    raise StoreError("checkpoint write failed")
            return save(key, value, **kw)

        monkeypatch.setattr(host.store, "meta_set", write)
        result = (await client.programs_run(program=plan(step(1), step(2)), arguments={}, wait_ms=500,
                                            operation_key="persist")).operation
        assert result.state == ("rejected" if nth == 1 else "failed")
        assert log == ([] if nth == 1 else [1])
        retry = await client.programs_run(program=plan(step(1), step(2)), arguments={}, operation_key="persist")
        assert retry.replayed and retry.operation.state == result.state


@pytest.mark.parametrize("fresh, effect", [(True, "transaction"), (False, "transaction"), (True, "none")])
async def test_restart_after_uncheckpointed_acquisition(tmp_path, monkeypatch, fresh, effect):
    log = []

    def station():
        host = instrument(tmp_path, log)

        @host.devices["lamp"].property(unit="1", evidence="simulated", read_effect=effect)
        def fifo() -> int:
            log.append(9)
            return 9

        return host

    async with station() as host, await connect(host) as client:
        read = {"kind": "read", "deviceId": "lamp", "property": "fifo", "fresh": fresh, "saveAs": "current"}
        save = host.store.meta_set

        def lose_after_read(key, value, **kw):
            if key.startswith("prog-ckpt:") and value and log:
                return
            return save(key, value, **kw)

        monkeypatch.setattr(host.store, "meta_set", lose_after_read)
        result = await client.programs_run(program=plan(read, PAUSE, step(2)), arguments={}, wait_ms=50)
        uid = result.operation.operation_id
        assert log == [9]
    async with station() as host, await connect(host) as client:
        result = (await client.operations_wait(uid, 1500)).operation
        assert result.state == "failed", log
        assert result.error.may_have_acted is (effect == "transaction")
        assert log == [9]


async def test_gateway_replacement_preserves_independent_cleanup(tmp_path):
    log = []
    async with (instrument(tmp_path / "a", log, bridge=True) as a,
                instrument(tmp_path / "b", log, bridge=True) as b,
                instrument(tmp_path / "c", log, bridge=True) as c):
        def mount(name, upstream):
            return UpstreamConfig(name=name, connector=lambda: connect_in_process(upstream.rpc))

        config = GatewayConfig(state_dir=tmp_path / "gw", upstreams=(mount("a", a), mount("b", b)),
                               principals=operator())
        async with Gateway(config) as host, await connect(host) as client:
            program = plan(step(1, "b/lamp"), PAUSE, step(9, "a/lamp"), **{"finally": [step(0, "b/lamp")]})
            uid = await pause(host, client, program)
            await host.remove_upstream("a")
            await host.add_upstream(mount("a", c), wait_s=1)
            result = (await client.operations_wait(uid, 2000)).operation
            assert result.state == "failed"
            assert log == [1, 0]



async def test_branch_outputs_preserve_iteration_and_declaration_order(tmp_path):
    repeat = {"kind": "repeat", "times": 2, "as": "i", "steps": [
        {"kind": "parallel", "branches": [
            [{"kind": "sleep", "durationMs": 30},
             {"kind": "let", "expr": "${i} * 10 + 1", "saveAs": "first", "appendTo": "data"}],
            [{"kind": "let", "expr": "${i} * 10 + 2", "saveAs": "second", "appendTo": "data"}],
        ]},
    ]}
    program = plan(repeat, output={"data": "${data}", "first": "${first}", "second": "${second}"})
    async with instrument(tmp_path, []) as host, await connect(host) as client:
        op = (await client.programs_run(program=program, arguments={}, wait_ms=1000)).operation
        assert op.result == {"data": [1, 2, 11, 12], "first": 11, "second": 12}


async def test_gateway_preflight_requires_equipment_history_only_for_recovery(tmp_path):
    from bhms.protocol.errors import BhmsError

    log = []
    async with instrument(tmp_path / "meter", log, bridge=True) as meter:
        mount = UpstreamConfig(name="a", connector=lambda: connect_in_process(meter.rpc))
        config = GatewayConfig(state_dir=tmp_path / "gw", upstreams=(mount,), principals=operator())
        async with Gateway(config) as host, await connect(host) as client:
            host.upstreams["a"].capabilities.pop("events", None)
            program = plan(step(3, "a/lamp"))
            assert not (await client.programs_validate(program)).valid
            with pytest.raises(BhmsError) as exc:
                await client.programs_run(program=program, arguments={}, operation_key="review")
            assert exc.value.bhms_code == "UNSUPPORTED"
            assert not log
            ordinary = {**program, "resumable": False}
            assert (await client.programs_validate(ordinary)).valid
            result = await client.programs_run(program=ordinary, arguments={}, operation_key="review", wait_ms=1000)
            assert result.operation.state == "completed"
            assert log == [3]


@pytest.mark.parametrize("kind", ["server", "gateway"])
async def test_volatile_coordinator_refuses_resume_only(kind):
    from bhms.protocol.errors import BhmsError

    if kind == "server":
        host = DeviceServer("volatile", store=None)
        host.device("meter").report_alive()
    else:
        host = Gateway(GatewayConfig(principals=operator()), memory=True)
    async with host, await connect(host) as client:
        assert not client.server.capabilities.programs.resumable
        program = plan({"kind": "sleep", "durationMs": 20})
        assert not (await client.programs_validate(program)).valid
        with pytest.raises(BhmsError) as exc:
            await client.programs_run(program=program, arguments={}, operation_key="volatile")
        assert exc.value.bhms_code == "UNSUPPORTED"
        assert not (await client.operations_list()).operations
        ordinary = {**program, "resumable": False}
        assert (await client.programs_run(program=ordinary, arguments={}, wait_ms=500)).operation.state == "completed"


@pytest.mark.parametrize("incident", [
    "live", "lost", "offline", "spare", "late", "anonymous", "legacy", "boundary",
    "relay", "relay-gap", "returned", "history-gap", "other-channel", "diagnostic", "live-epoch", "saved-epoch",
])
async def test_stop_at_instrument_blocks_cross_device_steps_and_cleanup(tmp_path, incident):
    effects = []
    first = instrument(tmp_path / "meter", effects, bridge=True)
    second = instrument(tmp_path / "sample", effects, bridge=True)
    first.device("spare", resources=["other"]).report_alive()
    cfg = GatewayConfig(state_dir=tmp_path / "gateway", upstreams=(
        UpstreamConfig(name="a", connector=lambda: connect_in_process(first.rpc)),
        UpstreamConfig(name="b", connector=lambda: connect_in_process(second.rpc))),
        principals=operator())
    program = plan(step(1, "a/lamp"), PAUSE, step(2, "b/lamp"), **{"finally": [step(0, "b/lamp")]})
    async with first, second, await connect(first) as local:
        async with Gateway(cfg) as host, await connect(host) as c:
            uid = await pause(host, c, program)
            if incident in ("live", "lost", "relay", "relay-gap", "live-epoch"):
                if incident == "live-epoch":
                    first.events.append("device.epoch", device_id="lamp", data={"epoch": 2})
                elif incident == "relay":
                    first.events.append("device.offline", device_id="lamp")
                elif incident == "relay-gap":
                    first.events.append("device.fault", device_id="lamp", data={"code": "UPSTREAM_EVENTS_GAP"})
                elif incident == "lost":
                    await host.upstreams["a"].client.close()
                else:
                    await local.stop("operator", device_ids=["lamp"])
                result = (await c.operations_wait(uid, 2000)).operation
                assert result.state == "canceled" and effects == [1]
                assert any(h.kind == "stop" for h in result.history)
                return
        if incident in ("spare", "boundary"):
            for _ in range(101):
                first.events.append("stop", device_id="spare", data={"outcome": "initiated"})
        if incident in ("offline", "boundary"):
            await local.stop("operator", device_ids=["lamp"])
        if incident == "late":
            first.events.append("stop", device_id="lamp", data={"outcome": "confirmed", "phase": "outcome"})
        if incident in ("returned", "other-channel"):
            device = "lamp" if incident == "returned" else "spare"
            first.events.append("device.offline", device_id=device)
            first.events.append("device.online", device_id=device)
        if incident in ("other-channel", "history-gap"):
            first.events.append("device.fault", device_id="spare" if incident == "other-channel" else "lamp",
                                data={"code": "UPSTREAM_EVENTS_GAP"})
        if incident in ("other-channel", "saved-epoch"):
            first.events.append("device.epoch", device_id="spare" if incident == "other-channel" else "lamp",
                                data={"epoch": 2})
        if incident == "diagnostic":
            first.events.append("device.fault", device_id="lamp", data={"code": "TEST_MARKER"})
        if incident == "anonymous":
            first.events.append("stop", data={"outcome": "initiated"})
        if incident == "legacy":
            first.events.append("stop", device_id="lamp", data={"outcome": "confirmed"})
        async with Gateway(cfg) as host, await connect(host) as c:
            result = (await c.operations_wait(uid, 2000)).operation
            allowed = incident in ("spare", "late", "other-channel", "diagnostic")
            assert result.state == ("completed" if allowed else "failed")
            assert effects == ([1, 2, 0] if allowed else [1])
            if not allowed:
                assert result.error.bhms_code == "INTERNAL" and result.error.may_have_acted
            replay = await c.programs_run(program=program, arguments={}, operation_key="resume")
            assert replay.replayed and replay.operation.operation_id == uid


async def test_compact_endpoint_stop_prevents_both_the_next_action_and_cleanup(tmp_path):
    from bhms.transport import compact as cp
    from helpers.compact_rig import BENCH
    from helpers.compact_script import scripted_rig

    effects = []
    lamp = instrument(tmp_path / "light", effects, bridge=True)
    async with lamp, scripted_rig(tmp_path, sidecar=BENCH) as (_, bridge, ep):
        cfg = GatewayConfig(state_dir=tmp_path / "gateway", principals=operator(), upstreams=(
            UpstreamConfig(name="board", connector=bridge.connector),
            UpstreamConfig(name="light", connector=lambda: connect_in_process(lamp.rpc))))
        read = {"kind": "read", "deviceId": "board/bench-rig", "property": "level", "fresh": True, "saveAs": "level"}
        program = plan(step(1, "light/lamp"), PAUSE, step(2, "light/lamp"), read, **{"finally": [step(0, "light/lamp")]})
        async with Gateway(cfg) as host, await connect(host) as c:
            uid = await pause(host, c, program)
            ep.say(cp.StopAck(cp.STOPACK_CONFIRMED, cp.EVIDENCE_MEASURED, 0, 0), kind=cp.TELEMETRY)
            result = (await c.operations_wait(uid, 2000)).operation
            assert result.state == "canceled" and effects == [1]
            assert any(h.kind == "stop" for h in result.history)
            assert not ep.of(cp.Stop) and not ep.of(cp.Read)


async def test_untargeted_stop_retains_mount_scope_for_the_next_gateway(tmp_path):
    effects = []
    first = instrument(tmp_path / "meter", effects, bridge=True)
    first.device("spare", resources=["other"]).report_alive()
    second = instrument(tmp_path / "sample", effects, bridge=True)
    cfg = GatewayConfig(state_dir=tmp_path / "gateway", upstreams=(
        UpstreamConfig(name="a", connector=lambda: connect_in_process(first.rpc)),
        UpstreamConfig(name="b", connector=lambda: connect_in_process(second.rpc))),
        principals=operator())
    async with first, second, Gateway(cfg) as host, await connect(host) as client:
        program = plan(step(1, "b/lamp"), PAUSE, step(2, "b/lamp"))
        uid = await pause(host, client, program)
        first.events.append("stop", data={"outcome": "initiated"})
        result = (await client.operations_wait(uid, 2000)).operation
        assert result.state == "completed" and effects == [1, 2]
        events = (await client.events_read(types=["stop"])).events
        assert {e.device_id for e in events} == {"a/lamp", "a/spare"}
        assert len(events) == 2 and all(e.data["outcome"] == "initiated" for e in events)


@pytest.mark.parametrize("history", ["quiet", "pages", "pruned", "busy"])
async def test_fixed_relay_retains_the_first_interruption_during_downtime(tmp_path, history, monkeypatch):
    first = instrument(tmp_path / "meter", [], bridge=True)
    cfg = GatewayConfig(state_dir=tmp_path / "gateway", principals=operator(),
                        upstreams=(UpstreamConfig(name="a", connector=lambda: connect_in_process(first.rpc)),))
    async with first:
        async with Gateway(cfg) as host, await connect(host) as client:
            cursor = (await client.events_read()).cursor
        reads = 0
        if history == "busy":
            read = first.events.read

            def with_telemetry(**params):
                nonlocal reads
                reads += 1
                if reads <= 8:
                    first.events.append("device.fault", device_id="lamp", data={"code": "DIAGNOSTIC"})
                return read(**params)

            monkeypatch.setattr(first.events, "read", with_telemetry)
        if history == "pages":
            for _ in range(251):
                first.events.append("device.fault", device_id="lamp", data={"code": "DIAGNOSTIC"})
        first.events.append("stop", device_id="lamp", data={"outcome": "initiated"})
        if history == "pruned":
            assert first.store.prune_events(2**63 - 1)
        for _ in range(2):
            async with Gateway(cfg) as host, await connect(host) as client:
                page = await client.events_read(after=cursor, types=["stop", "device.fault"], limit=500)
                stops = [e.device_id for e in page.events if e.type == "stop"]
                gaps = [e.device_id for e in page.events if (e.data or {}).get("code") == "UPSTREAM_EVENTS_GAP"]
                assert not page.gap
                assert stops == ([] if history == "pruned" else ["a/lamp"])
                assert gaps == (["a/lamp"] if history == "pruned" else [])
        if history == "busy":
            assert reads == 2  # One short page on each boot, then subscribe from its cursor.


@pytest.mark.parametrize("relay", [False, True])
@pytest.mark.parametrize("reacquire", [False, True])
async def test_sample_age_after_restart(tmp_path, relay, reacquire):
    """A restored age is historical. Only a new acquisition can start a new clock."""
    from contextlib import AsyncExitStack

    calls = []
    device = "a/lamp" if relay else "lamp"
    take = dict(kind="read", deviceId=device, property="revision", saveAs="r", fresh=True)
    more = [dict(take, saveAs="again")] if reacquire else []
    name = "again" if reacquire else "r"
    use = dict(step("${" + name + ".value}", device), maxSampleAgeMs={name: 5000})
    program = plan(take, PAUSE, *more, use, bhmsProgram="2027-01-15")

    async with AsyncExitStack() as stack:
        if relay:
            peer = await stack.enter_async_context(instrument(tmp_path / "up", calls, extra=True, bridge=True))

        def station():
            if not relay:
                return instrument(tmp_path, calls, extra=True)
            mount = UpstreamConfig(name="a", connector=lambda: connect_in_process(peer.rpc))
            return Gateway(GatewayConfig(state_dir=tmp_path / "gw", upstreams=(mount,), principals=operator()))

        async with station() as host, await connect(host) as client:
            uid = await pause(host, client, program)
        async with station() as host, await connect(host) as client:
            op = (await client.operations_wait(uid, 3000)).operation
            if reacquire:
                assert op.state == "completed" and calls == [2], op
            else:
                assert op.state == "failed" and op.error.bhms_code == "STALE", op
                assert op.error.field.endswith(".maxSampleAgeMs.r") and not op.error.may_have_acted
            assert (await client.programs_run(program=program, arguments={}, operation_key="resume")).replayed
            assert calls == ([2] if reacquire else [])
