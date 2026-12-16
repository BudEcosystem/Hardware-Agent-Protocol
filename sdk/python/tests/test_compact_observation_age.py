"""Delayed Compact VALUEs cannot refresh old readings or outlive a setting change."""
import asyncio
import copy
import math
import struct
import time

import pytest
from helpers.compact_rig import BENCH, compact_gateway
from helpers.compact_script import scripted_rig

from bhms.protocol.errors import BhmsError
from bhms.testing.compact_endpoint import TO_GATEWAY
from bhms.transport import compact as cp

DEVICE = "bench-rig"


def temperature(request, sequence, value, age=0):
    return cp.Value(request, 1, cp.Q_VALID, 0, sequence, age, struct.pack("<f", value))


async def publish(bridge, ep, frame):
    """Wait for the real publication task even when it discards a stale frame."""
    received = asyncio.Event()
    original = bridge._publish

    async def observe(*args):
        await original(*args)
        received.set()

    bridge._publish = observe
    try:
        ep.say(frame, kind=cp.TELEMETRY)
        await asyncio.wait_for(received.wait(), 2)
    finally:
        bridge._publish = original


@pytest.mark.parametrize("retry", [False, True])
async def test_shared_clock_charges_wire_time_once_from_first_read(tmp_path, native, retry):
    async with compact_gateway(tmp_path, native) as lab:
        lab.wire.hold(TO_GATEWAY)
        start = time.monotonic()
        pending = asyncio.create_task(lab.client.properties_read("rig/" + DEVICE, "level", fresh=True))
        try:
            async with asyncio.timeout(3):
                while len(lab.wire.sent(cp.Value, TO_GATEWAY)) < 1 + int(retry):
                    await asyncio.sleep(.002)
            await asyncio.sleep(.055)
        finally:
            lab.wire.release(TO_GATEWAY)
        obs = (await pending).observation
        elapsed = (time.monotonic() - start) * 1000
        assert obs.sequence == 1 and obs.value == 0
        # The board reports 3 ms. Include all waits, even when the first
        # response arrives after the retry. Allow two extra rounding steps.
        assert 55 + 3 + 250 * int(retry) <= obs.age_ms <= math.ceil(elapsed) + 3 + 2


@pytest.mark.parametrize("age", [0, 7, cp.AGE_UNKNOWN])
async def test_unsolicited_values_have_no_transport_bound(tmp_path, age):
    async with scripted_rig(tmp_path, sidecar=BENCH) as (client, bridge, ep):
        await publish(bridge, ep, temperature(0, 10, 42, age))
        old = (await client.properties_read(DEVICE, "temp")).observation
        assert old.value == 42 and old.quality == "valid" and old.sequence == 10
        assert old.age_ms is old.acquired_at is None and not ep.of(cp.Read)
        ep.on[cp.Read] = lambda peer, m: peer.say(temperature(m.request, 11, 21.5, 5))
        current = (await client.properties_read(DEVICE, "temp", max_age_ms=30000)).observation
        assert current.sequence == 11 and current.value == 21.5 and current.age_ms >= 5
        assert len(ep.of(cp.Read)) == 1


async def test_age_limited_transaction_needs_a_new_authorized_read(tmp_path):
    description = copy.deepcopy(BENCH)
    description["properties"]["temp"]["readEffect"] = "transaction"
    async with scripted_rig(tmp_path, sidecar=description) as (client, bridge, ep):
        await publish(bridge, ep, temperature(0, 10, 42))
        assert (await client.properties_read(DEVICE, "temp")).observation.value == 42
        assert not ep.of(cp.Read)
        ep.on[cp.Read] = lambda peer, m: peer.say(temperature(m.request, 11, 21.5, cp.AGE_UNKNOWN))
        with pytest.raises(BhmsError) as err:
            await client.properties_read(DEVICE, "temp", max_age_ms=30000)
        assert err.value.bhms_code == "STALE" and err.value.may_have_acted and err.value.retry == "never"
        assert (await client.properties_read(DEVICE, "temp")).observation.value == 21.5
        assert len(ep.of(cp.Read)) == 1


async def test_unbounded_telemetry_cannot_authorize_a_dependent_action(tmp_path):
    description = copy.deepcopy(BENCH)
    description["actions"]["set_level"]["requiresFresh"] = [{"property": "temp", "maxAgeMs": 30000}]
    async with scripted_rig(tmp_path, sidecar=description) as (client, bridge, ep):
        await publish(bridge, ep, temperature(0, 1, 21.5))
        ep.on[cp.Read] = lambda peer, m: peer.say(cp.Value(m.request, 1, cp.Q_INVALID, 0, 2, cp.AGE_UNKNOWN))
        with pytest.raises(BhmsError) as err:
            await client.actions_invoke(DEVICE, "set_level", {"value": 2.1}, wait_ms=2000)
        assert err.value.bhms_code == "STALE" and not err.value.may_have_acted
        assert len(ep.of(cp.Read)) == 1 and not ep.of(cp.Invoke)


@pytest.mark.parametrize("late", [9, 10])
async def test_reordered_or_repeated_telemetry_cannot_replace_a_later_read(tmp_path, late):
    async with scripted_rig(tmp_path, sidecar=BENCH) as (client, bridge, ep):
        ep.on[cp.Read] = lambda peer, m: peer.say(temperature(m.request, 10, 21.5))
        first = (await client.properties_read(DEVICE, "temp", fresh=True)).observation
        await publish(bridge, ep, temperature(0, late, 42))
        current = (await client.properties_read(DEVICE, "temp")).observation
        assert current.value == 21.5 and current.sequence == first.sequence
        assert current.age_ms >= first.age_ms and current.acquired_at == first.acquired_at
        assert len(ep.of(cp.Read)) == 1


async def test_reconnecting_to_the_same_boot_cannot_restore_pre_effect_telemetry(tmp_path):
    async with scripted_rig(tmp_path, sidecar=BENCH) as (client, bridge, ep):
        ep.on[cp.Invoke] = lambda peer, m: peer.say(cp.Result(m.handle, cp.ST_COMPLETED, cp.EVIDENCE_REPORTED, 0, b"\x01"))
        op = (await client.actions_invoke(DEVICE, "set_level", {"value": 74.2}, wait_ms=2000)).operation
        assert op.state == "completed"
        prior = bridge.incarnation
        bridge._suspend_observations()
        bridge._needs_hello.set()
        async with asyncio.timeout(3):
            while not bridge.ready:
                await asyncio.sleep(.005)
        assert bridge.incarnation == prior
        await publish(bridge, ep, cp.Value(0, 0, cp.Q_VALID, 1, 1, 3, struct.pack("<H", 222)))
        ep.on[cp.Read] = lambda peer, m: peer.say(cp.Value(m.request, 0, cp.Q_VALID, 1, 2, 3, struct.pack("<H", 742)))
        current = (await client.properties_read(DEVICE, "level")).observation
        assert current.value == 742 and current.sequence == 2 and len(ep.of(cp.Read)) == 1
