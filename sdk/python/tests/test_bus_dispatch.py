"""A bus can be busy after admission, including when the action owns its resources."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from bhms import DeviceServer
from bhms.protocol.errors import BhmsError
from bhms.testing import connect


@asynccontextmanager
async def occupied(server, monkeypatch):
    lock = server.bus_lock("shared")
    async with lock:
        acquire = lock.acquire
        waiting = asyncio.Event()

        async def observe():
            waiting.set()
            return await acquire()

        monkeypatch.setattr(lock, "acquire", observe)
        yield waiting


@pytest.mark.parametrize("event", ["release", "old-reading", "offline", "cancel", "deadline", "unchanged"])
async def test_bus_wait_does_not_authorize_a_late_handler(monkeypatch, event):
    server = DeviceServer("lab", store=None)
    dev = server.device("balance", resources=["pan"])
    calls = []

    @dev.property(unit="1", evidence="simulated")
    def state() -> int:
        calls.append("state")
        return 1

    @dev.action(effect="reversible", idempotency="relative", bus="shared",
                max_duration_ms=3000, requires_lease=True, on_lease_loss="finish", cancel="supported",
                requires_fresh={"state": 100 if event == "old-reading" else 5000})
    def tare(ctx) -> None:
        calls.append("tare")

    async with connect(server) as client:
        lease = (await client.leases_acquire(["pan"], 5000)).lease
        args = dict(lease_id=lease.lease_id, operation_key="one", wait_ms=0,
                    deadline_ms=150 if event == "deadline" else None)
        async with occupied(server, monkeypatch) as waiting:
            op = (await client.actions_invoke("balance", "tare", {}, **args)).operation
            await asyncio.wait_for(waiting.wait(), 2)
            if event == "release":
                await client.leases_release(lease.lease_id)
            elif event == "old-reading":
                await asyncio.sleep(.16)
            elif event == "offline":
                dev.report_unreachable()
            elif event == "cancel":
                await client.operations_cancel(op.operation_id)
            elif event == "deadline":
                await asyncio.sleep(.23)
        result = (await client.operations_wait(op.operation_id, 2000)).operation
        assert calls == (["state", "tare"] if event == "unchanged" else ["state"])
        if event == "unchanged":
            assert result.state == "completed"
        else:
            assert result.effect == "none"
            if event == "cancel":
                assert result.state == "canceled"
            else:
                assert result.state == "failed" and result.error.may_have_acted is False
                assert result.error.bhms_code == {"release": "LEASE_EXPIRED", "deadline": "DEADLINE_EXCEEDED",
                                                  "offline": "DEVICE_UNAVAILABLE", "old-reading": "STALE"}[event]
                if event == "old-reading":
                    assert result.error.field == "requiresFresh[0]"
        replay = await client.actions_invoke("balance", "tare", {}, **args)
        assert replay.replayed and replay.operation.operation_id == op.operation_id


@pytest.mark.parametrize("implicit", [False, True])
async def test_queued_transaction_never_migrates_to_a_replacement_grant(monkeypatch, implicit):
    server = DeviceServer("lab", store=None)
    dev = server.device("meter", resources=["channel"])
    samples = []

    @dev.property(unit="1", evidence="simulated", bus="shared", read_effect="transaction",
                  requires_lease=True, resources=["channel"])
    def sample() -> int:
        samples.append(1)
        return len(samples)

    async with connect(server) as client:
        lease = (await client.leases_acquire(["channel"], 5000)).lease
        async with occupied(server, monkeypatch) as waiting:
            pending = asyncio.create_task(client.properties_read(
                "meter", "sample", challenge="first", lease_id=None if implicit else lease.lease_id))
            await asyncio.wait_for(waiting.wait(), 2)
            await client.leases_release(lease.lease_id)
            replacement = (await client.leases_acquire(["channel"], 5000)).lease
        with pytest.raises(BhmsError) as failure:
            await pending
        assert failure.value.bhms_code in ("FENCED", "LEASE_EXPIRED") and not failure.value.may_have_acted
        assert not samples
        current = await client.properties_read("meter", "sample", challenge="new", lease_id=replacement.lease_id)
        assert current.observation.value == 1 and samples == [1]


async def test_native_remote_prerequisite_is_distinct_and_rechecked_on_the_bus(monkeypatch):
    server = DeviceServer("lab", store=None)
    stage = server.device("stage", resources=["axis"])
    meter = server.device("meter")
    for source in (stage, meter):
        source.property(name="level", schema=bool, evidence="simulated")
        source.report_alive()
    marks = []

    @stage.action(effect="reversible", idempotency="absolute", bus="shared", max_duration_ms=2000,
                  requires_fresh=[{"property": "level", "maxAgeMs": 5000},
                                  {"deviceId": "meter", "property": "level", "maxAgeMs": 5000}])
    def mark(ctx):
        marks.append(1)

    async with connect(server) as client:
        await stage.publish("level", True)
        with pytest.raises(BhmsError) as missing:
            await client.actions_dry_run("stage", "mark", {})
        assert missing.value.field == "requiresFresh[1]"
        await meter.publish("level", True)
        async with occupied(server, monkeypatch) as waiting:
            op = (await client.actions_invoke("stage", "mark", {}, wait_ms=0)).operation
            await asyncio.wait_for(waiting.wait(), 2)
            await meter.publish("level", None, quality="invalid")
        result = (await client.operations_wait(op.operation_id, 1500)).operation
        assert result.state == "failed" and result.effect == "none"
        assert result.error.bhms_code == "STALE" and result.error.field == "requiresFresh[1]"
        assert not marks
        await meter.publish("level", True)
        assert (await client.actions_invoke("stage", "mark", {}, wait_ms=1000)).operation.state == "completed"
        assert marks == [1]


async def test_stop_before_dispatch_suppresses_a_pending_sensor_transaction(monkeypatch):
    server = DeviceServer("lab", store=None)
    stage = server.device("stage", resources=["wheel"])
    meter = server.device("meter", resources=["sample"])
    release = asyncio.Event()
    effects = []

    @meter.property(unit="1", evidence="simulated", read_effect="transaction", bus="shared")
    def fifo() -> int:
        effects.append("consume")
        return 1

    @stage.action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def hold(ctx):
        await release.wait()

    @stage.action(effect="reversible", idempotency="relative", max_duration_ms=5000,
                  requires_fresh=[{"deviceId": "meter", "property": "fifo", "maxAgeMs": 5000}])
    def mark(ctx):
        effects.append("mark")

    async with connect(server) as client:
        async with occupied(server, monkeypatch) as waiting:
            await meter.publish("fifo", 1)
            await client.actions_invoke("stage", "hold", {}, wait_ms=0)
            op = (await client.actions_invoke("stage", "mark", {}, wait_ms=0)).operation
            assert op.state == "accepted"
            await meter.publish("fifo", None, quality="invalid")
            release.set()
            await asyncio.wait_for(waiting.wait(), 2)
            stop = (await client.stop("end inspection", device_ids=["stage"])).stops[0]
        async with server.bus_lock("shared"):
            pass  # drain any outstanding waiter
        result = (await client.operations_wait(op.operation_id, 1500)).operation
        assert effects == []
        assert op.operation_id in stop.canceled_operations and result.state == "canceled" and result.effect == "none"


@pytest.mark.parametrize("mode, target", [("read", "meter"), ("invoke", "stage"), ("invoke", "meter"),
                                          ("program", "stage")])
async def test_stop_while_first_acquisition_is_waiting_on_bus(monkeypatch, mode, target):
    server = DeviceServer("lab", store=None)
    meter = server.device("meter", resources=["sample"])
    stage = server.device("stage", resources=["stage"])
    effects = []

    @meter.property(unit="1", evidence="simulated", read_effect="transaction", bus="shared")
    def fifo() -> int:
        effects.append("consume")
        return 1

    @stage.action(effect="reversible", idempotency="relative", max_duration_ms=5000,
                  requires_fresh=[{"deviceId": "meter", "property": "fifo", "maxAgeMs": 5000}])
    def mark(ctx):
        effects.append("mark")

    async with connect(server) as client:
        async with occupied(server, monkeypatch) as waiting:
            if mode == "program":
                program = {"bhmsProgram": "2027-01-15", "name": "mark", "description": "Test a sample",
                           "input": {"type": "object", "properties": {}, "additionalProperties": False},
                           "maxDurationMs": 8000,
                           "steps": [{"kind": "read", "deviceId": "meter", "property": "fifo", "fresh": True,
                                      "timeoutMs": 2000, "saveAs": "sample"},
                                     {"kind": "invoke", "deviceId": "stage", "action": "mark", "arguments": {}}]}
                call = client.programs_run(program=program, arguments={}, wait_ms=4000)
            elif mode == "invoke":
                call = client.actions_invoke("stage", "mark", {}, wait_ms=3000)
            else:
                call = client.properties_read("meter", "fifo", fresh=True)
            task = asyncio.create_task(call)
            await asyncio.wait_for(waiting.wait(), 2)
            await client.stop("interrupted", device_ids=[target])
        if mode == "program":
            assert (await task).operation.state == "canceled"
        else:
            with pytest.raises(BhmsError) as exc:
                await task
            assert exc.value.bhms_code == "DEVICE_UNAVAILABLE" and not exc.value.may_have_acted
        assert effects == []


@pytest.mark.parametrize("program", [False, True])
async def test_a_description_change_while_waiting_for_the_bus_blocks_the_handler(monkeypatch, program):
    server = DeviceServer("lab", store=None)
    dev = server.device("balance", resources=["pan"])
    commands = []

    @dev.action(effect="reversible", idempotency="relative", bus="shared", max_duration_ms=3000)
    def tare(ctx) -> None:
        commands.append("tare")

    async with connect(server) as client:
        pin = (await client.devices_describe("balance")).description.digest
        scan = {"bhmsProgram": "2027-01-15", "name": "zero", "description": "Zero the balance.",
                "maxDurationMs": 5000, "descriptionDigests": {"balance": pin},
                "input": {"type": "object", "properties": {}, "additionalProperties": False},
                "steps": [{"kind": "invoke", "deviceId": "balance", "action": "tare", "arguments": {}}]}

        async def submit():
            if program:
                return await client.programs_run(program=scan, arguments={}, operation_key="tare", wait_ms=0)
            return await client.actions_invoke("balance", "tare", {}, description_digest=pin,
                                               operation_key="tare", wait_ms=0)

        async with occupied(server, monkeypatch) as waiting:
            started = (await submit()).operation
            await asyncio.wait_for(waiting.wait(), 2)
            dev.name = "Replacement"
            dev.invalidate()
            assert dev.digest != pin
        result = (await client.operations_wait(started.operation_id, 3000)).operation
        assert not commands
        assert result.state == "failed" and result.error.bhms_code == "STALE"
        child = (await client.operations_list(parent_operation_id=started.operation_id)).operations[0] if program else result
        assert child.effect == "none" and not child.error.may_have_acted
        assert child.error.field == "descriptionDigest"
        assert (await submit()).replayed


async def test_program_sample_lifetime_bounds_queued_child(monkeypatch):
    server = DeviceServer("lab", store=None)
    dev = server.device("meter")
    calls = []

    @dev.property(unit="1", evidence="simulated")
    def sample() -> int:
        calls.append("sample")
        return 1

    @dev.action(effect="reversible", idempotency="absolute", bus="shared", max_duration_ms=3000)
    def apply(ctx) -> None:
        calls.append("apply")

    program = {"bhmsProgram": "2027-01-15", "name": "trial", "description": "Measure once.", "maxDurationMs": 5000,
               "input": {"type": "object", "properties": {}, "additionalProperties": False},
               "steps": [dict(kind="read", deviceId="meter", property="sample", saveAs="r", fresh=True),
                         dict(kind="invoke", deviceId="meter", action="apply", arguments={}, maxSampleAgeMs={"r": 200})]}
    async with connect(server) as client:
        async with occupied(server, monkeypatch) as waiting:
            op = (await client.programs_run(program=program, arguments={}, operation_key="test", wait_ms=0)).operation
            await asyncio.wait_for(waiting.wait(), 2)
            await asyncio.sleep(.3)
        result = (await client.operations_wait(op.operation_id, 2000)).operation
        assert result.state == "failed" and result.error.bhms_code == "DEADLINE_EXCEEDED", result
        child, = (await client.operations_list(parent_operation_id=op.operation_id)).operations
        # PRG-011 counts entry into dispatch even with a child proof of no action.
        assert not child.error.may_have_acted and result.error.may_have_acted
        assert calls == ["sample"]
