"""Acquisition ordering and evidence boundaries for cascaded instrument calls."""

from __future__ import annotations

import asyncio

import pytest
from helpers.gateway_rig import rig

from bhms import DeviceServer, Range, Reading
from bhms.protocol.errors import BhmsError
from bhms.testing import connect


async def test_verify_age_limit_never_reuses_the_pre_command_encoder():
    server = DeviceServer("experiment", store=None)
    stage = server.device("stage")
    position = 4.0
    reads = []

    @stage.property(unit="mm", evidence="measured")
    def encoder() -> float:
        reads.append(position)
        return position

    @stage.action(effect="reversible", idempotency="absolute", completion_evidence="measured",
                  verified_by=["encoder"], max_duration_ms=2000)
    async def align(ctx) -> None:
        nonlocal position
        position = 6.0  # drift during a failed move to 4 mm
        await ctx.verify("encoder", lambda v: v == 4.0, max_age_ms=60000)

    async with connect(server) as client:
        await client.properties_read("stage", "encoder", fresh=True)
        op = (await client.actions_invoke("stage", "align", {}, require={"effect": "verified"}, wait_ms=2000)).operation
        assert (op.state, op.effect) == ("failed", "unverified")
        assert op.error.bhms_code == "UNVERIFIED" and op.error.may_have_acted
        assert reads == [4.0, 6.0]
        assert op.evidence.observations["encoder"].value == 6.0


@pytest.mark.parametrize("fault", ["negative", "error"])
async def test_a_second_async_verification_must_also_confirm(fault):
    server = DeviceServer("experiment", store=None)
    dev = server.device("stage")

    @dev.property(unit="mm", evidence="measured")
    def encoder() -> float:
        return 2.0

    async def check(value):
        if fault == "error":
            raise ValueError("missing calibration")
        return value == 4.0

    @dev.action(effect="reversible", idempotency="absolute", completion_evidence="measured",
                verified_by=["encoder"], max_duration_ms=2000)
    async def align(ctx) -> None:
        await ctx.verify("encoder", lambda v: v > 0)
        try:
            await ctx.verify("encoder", check)
        except ValueError:
            pass

    async with connect(server) as client:
        op = (await client.actions_invoke("stage", "align", {}, require={"effect": "verified"}, wait_ms=2000)).operation
        assert (op.state, op.effect, op.error.bhms_code) == ("failed", "unverified", "UNVERIFIED")


@pytest.mark.parametrize("newer", [False, True])
async def test_late_read_started_before_a_move_cannot_restore_old_position(newer):
    server = DeviceServer("experiment", store=None)
    stage = server.device("stage")
    position = 1.0
    started, release = asyncio.Event(), asyncio.Event()

    @stage.property(unit="mm", evidence="simulated", timeout_ms=5000)
    async def encoder() -> float:
        value = position
        if not started.is_set():
            started.set()
            await release.wait()
        return value

    @stage.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    async def move(ctx) -> None:
        nonlocal position
        position = 2.0

    async with connect(server) as client:
        old = asyncio.create_task(client.properties_read("stage", "encoder", fresh=True))
        try:
            await asyncio.wait_for(started.wait(), 2)
            op = (await client.actions_invoke("stage", "move", {}, wait_ms=1000)).operation
            assert op.state == "completed"
            if newer:
                assert (await client.properties_read("stage", "encoder", fresh=True)).observation.value == 2.0
        finally:
            release.set()
        with pytest.raises(BhmsError, match="acquisition") as err:
            await old
        assert err.value.bhms_code == "STALE"
        assert (await client.properties_read("stage", "encoder")).observation.value == 2.0


@pytest.mark.parametrize("populated", [False, True])
async def test_push_only_cannot_answer_a_challenge(populated):
    server = DeviceServer("experiment", store=None)
    dev = server.device("meter")
    dev.property(name="pulse", schema=Range(0, 10, unit="1"), evidence="simulated")
    async with connect(server) as client:
        if populated:
            await dev.publish("pulse", 3)
        for options in ({"challenge": "n-1"}, {"fresh": True}, {"max_age_ms": 1000, "challenge": "n-2"}):
            with pytest.raises(BhmsError) as err:
                await client.properties_read("meter", "pulse", **options)
            assert (err.value.bhms_code, err.value.field) == ("STALE", "fresh")
        plain = (await client.properties_read("meter", "pulse")).observation
        assert plain.challenge is None and plain.value == (3 if populated else None)


async def test_challenge_only_belongs_to_its_request():
    server = DeviceServer("experiment", store=None)
    dev = server.device("meter")
    reads = []

    @dev.property(unit="1", evidence="simulated", read_effect="transaction")
    def pulse(challenge=None) -> int:
        reads.append(challenge)
        return len(reads)

    async with connect(server) as client:
        first = (await client.properties_read("meter", "pulse", challenge="n-1")).observation
        cached = (await client.properties_read("meter", "pulse")).observation
        assert first.challenge == "n-1" and cached.challenge is None
        assert first.sequence == cached.sequence and reads == ["n-1"]


@pytest.mark.parametrize("echo", [None, "earlier"])
async def test_client_rejects_missing_or_unrelated_echo_without_repeating_transaction(monkeypatch, echo):
    server = DeviceServer("experiment", store=None)
    dev = server.device("meter")
    acquired = []

    @dev.property(unit="1", evidence="simulated", read_effect="transaction")
    def pulse(challenge=None) -> int:
        acquired.append(challenge)
        return len(acquired)

    @dev.property(unit="1", evidence="simulated")
    def reference() -> int:
        return 5

    async def broken(device, name, **kw):
        obs = await read(device, name, **kw)
        if name == "pulse":
            if echo is None:
                obs.pop("challenge")
            else:
                obs["challenge"] = echo
        return obs

    async with connect(server) as client:
        read = server.observations.read
        monkeypatch.setattr(server.observations, "read", broken)
        with pytest.raises(BhmsError) as single:
            await client.properties_read("meter", "pulse", challenge="single")
        with pytest.raises(BhmsError) as batch:
            await client.properties_read_batch("meter", ["reference", "pulse"], challenge="batch")
        for failure in (single, batch):
            err = failure.value
            assert (err.bhms_code, err.field, err.retry, err.may_have_acted) == ("STALE", "challenge", "never", True)
        assert acquired == ["single", "batch"]


async def test_gateway_checks_echo_even_for_a_raw_client(tmp_path, monkeypatch):
    async with rig(tmp_path, names=("a",)) as lab:
        client = await lab.client()
        hub = lab.servers["a"].observations
        read = hub.read

        async def broken(*args, **kw):
            return {**await read(*args, **kw), "challenge": "wrong"}

        monkeypatch.setattr(hub, "read", broken)
        method = "properties/read"
        params = {"deviceId": "a/axis-1", "property": "position", "challenge": "new"}
        with pytest.raises(BhmsError) as failure:
            await client.session.request(method, client._params(method, params))
        assert failure.value.bhms_code == "STALE" and not failure.value.may_have_acted


@pytest.mark.parametrize("fault", ["late", "failed"])
async def test_consumed_transaction_must_not_look_safe_to_repeat(fault):
    server = DeviceServer("experiment", store=None)
    meter = server.device("meter")
    reads = []

    @meter.property(unit="1", evidence="simulated", read_effect="transaction")
    def fifo() -> int:
        reads.append(1)
        if fault == "failed":
            raise TimeoutError("response missing")
        return Reading(2, latency_ms=3000)

    async with connect(server) as client:
        with pytest.raises(BhmsError) as failure:
            await client.properties_read("meter", "fifo", challenge="trial", max_age_ms=500)
        assert failure.value.bhms_code == "STALE" and failure.value.may_have_acted
        assert failure.value.retry == "never" and len(reads) == 1


@pytest.mark.parametrize("latency", [None, -20, float("nan"), float("inf")])
async def test_unknown_or_invalid_latency_never_makes_a_sample_fresh(latency):
    server = DeviceServer("experiment", store=None)
    dev = server.device("sensor")

    @dev.property(unit="1", evidence="reported", schema=float)
    def cloud() -> Reading:
        return Reading(2, latency_ms=latency)

    dev.property(name="feed", schema=float, unit="1", evidence="reported", validity_ms=3000)
    async with connect(server) as client:
        published = await dev.publish("feed", 3, latency_ms=latency)
        assert published["quality"] == "stale"
        for prop in ("feed", "cloud"):
            obs = (await client.properties_read("sensor", prop)).observation
            assert obs.age_ms is None and obs.acquired_at is None
            with pytest.raises(BhmsError) as failure:
                await client.properties_read("sensor", prop, max_age_ms=60000)
            assert (failure.value.bhms_code, failure.value.field) == ("STALE", "maxAgeMs")


@pytest.mark.parametrize("outcome", ["supported", "refused", "replay", "missing"])
async def test_conformance_challenge_uses_a_supported_source_and_checks_retention(outcome):
    from bhms.conformance.checks.v03 import read_challenge_echo
    from bhms.conformance.context import Context
    from bhms.conformance.core import CheckFailed, Skipped
    from bhms.conformance.wire import Response

    class Lab(Context):
        def __init__(self):
            self.seed, self._counter = 7, 0
            self.calls = []

        async def devices(self):
            return [{"deviceId": "meter", "status": "online"}]

        async def describe(self, device_id):
            return {"properties": {"fifo": {"readEffect": "transaction"}, "pulse": {}, "volts": {}}}

        async def call(self, method, params):
            self.calls.append(params["property"])
            if params["property"] == "pulse" or outcome == "refused":
                return Response({"error": {"data": {"bhmsCode": "STALE", "mayHaveActed": False}}}, {})
            obs = {}
            if "challenge" in params and outcome != "missing":
                obs["challenge"] = params["challenge"]
            elif outcome == "replay":
                obs["challenge"] = "older"
            return Response({"result": {"observation": obs}}, {})

    lab = Lab()
    if outcome == "supported":
        await read_challenge_echo(lab)
        assert lab.calls == ["pulse", "volts", "volts"]
    else:
        with pytest.raises(Skipped if outcome == "refused" else CheckFailed):
            await read_challenge_echo(lab)
    assert "fifo" not in lab.calls


async def test_batch_age_and_validity_include_time_waiting_for_other_members():
    server = DeviceServer("lab", store=None)
    meter = server.device("meter")
    samples = []

    @meter.property(unit="1", evidence="simulated", validity_ms=300, read_effect="transaction")
    def pulse() -> int:
        samples.append(1)
        return Reading(len(samples), latency_ms=250)

    @meter.property(unit="1", evidence="simulated")
    async def second() -> int:
        await asyncio.sleep(.110)
        return 2

    async with connect(server) as client:
        batch = await client.properties_read_batch("meter", ["pulse", "second"], challenge="trial")
        first = batch["observations"]["pulse"]
        assert first["ageMs"] >= 350 and first["quality"] == "stale" and first["challenge"] == "trial"
        with pytest.raises(BhmsError) as refused:
            await client.properties_read_batch("meter", ["pulse", "pulse", "second"], challenge="again", max_age_ms=300)
        error = refused.value
        assert (error.bhms_code, error.field, error.bound) == ("STALE", "maxAgeMs", 300)
        assert error.may_have_acted and error.retry == "never"
        assert len(samples) == 2


@pytest.mark.parametrize("batch", [False, True])
async def test_gateway_age_includes_transit_and_batch_wait_even_for_retained_reads(tmp_path, monkeypatch, batch):
    async with rig(tmp_path, names=("a",), conformance=True) as lab:
        client = await lab.client()
        lease = (await client.leases_acquire(["a/axis-1/motion"], 5000)).lease
        upstream = lab.gateway.upstreams["a"]
        send = upstream.call

        async def slow(method, params, **kw):
            result = await send(method, params, **kw)
            if method == "properties/read":
                if batch and params["property"] == "fifo":
                    # Old enough to expire only while the second member is being returned.
                    result["observation"]["ageMs"] = 250
                else:
                    await asyncio.sleep(.110)
            return result

        monkeypatch.setattr(upstream, "call", slow)
        params = {"deviceId": "a/axis-1", "leaseId": lease.lease_id, "challenge": "take-one"}
        if batch:
            params.update(properties=["fifo", "position"], maxAgeMs=300)
        else:
            params.update(property="fifo", maxAgeMs=60)
        with pytest.raises(BhmsError) as refused:
            await client.request("properties/read", params)
        error = refused.value
        assert (error.bhms_code, error.field, error.bound) == ("STALE", "maxAgeMs", params["maxAgeMs"])
        assert error.may_have_acted and error.retry == "never"
        sample = (await client.properties_read("a/axis-1", "fifo")).observation
        assert sample.value == 1 and sample.age_ms >= (350 if batch else 100) and sample.challenge is None
        assert lab.axes["a"].fifo_reads == 1
        measured = await client.properties_read("a/axis-1", "position", challenge="new")
        assert measured.observation.age_ms >= 100
        with pytest.raises(BhmsError) as passive:
            await client.properties_read("a/axis-1", "position", challenge="next", max_age_ms=60)
        assert not passive.value.may_have_acted and passive.value.bhms_code == "STALE"


@pytest.mark.parametrize("latency", [None, 30_000])
@pytest.mark.parametrize("newer", [False, True])
async def test_delayed_push_cannot_restore_a_pre_move_position(latency, newer):
    server = DeviceServer("experiment", store=None)
    stage = server.device("stage")
    reads = []

    @stage.property(unit="mm", evidence="simulated")
    def encoder() -> float:
        reads.append("read")
        return 2.0

    @stage.property(unit="1", evidence="simulated", read_effect="transaction")
    def counter() -> float:
        reads.append("consumed")
        return 7

    @stage.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    async def move(ctx):
        return {}

    async with connect(server) as client:
        moved = await client.actions_invoke("stage", "move", {}, wait_ms=1000)
        assert moved.operation.state == "completed"
        if newer:
            assert (await client.properties_read("stage", "encoder", fresh=True)).observation.value == 2.0
        await stage.publish("encoder", 1.0, latency_ms=latency)
        assert (await client.properties_read("stage", "encoder")).observation.value == 2.0
        await stage.publish("encoder", 3.0)
        assert (await client.properties_read("stage", "encoder")).observation.value == 3.0
        await stage.publish("counter", 6, latency_ms=latency)
        assert (await client.properties_read("stage", "counter")).observation.value == 6
        assert reads == ["read"]
