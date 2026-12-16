"""Retained and in-flight sensor data must belong to the current MCU, even after a fast reboot."""
from __future__ import annotations

import asyncio
import copy
import struct

import pytest
from helpers.compact_rig import BENCH, compact_gateway
from helpers.compact_script import Scripted, scripted_rig
from helpers.gateway_rig import principals, rig

from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import token_digest
from bhms.testing.compact_endpoint import TO_DEVICE
from bhms.transport import compact as cp

DEVICE = "bench-rig"


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(.005)


async def restart(ep, bridge, *, advance=True):
    before = bridge.incarnation
    ep.epoch += int(advance)
    # The independent simulator's connection manager requests a new HELLO.
    bridge._needs_hello.set()
    await until(lambda: bridge.ready and bridge.incarnation != before)


def valid(ep, message):
    ep.say(cp.Value(message.request, message.prop, cp.Q_VALID, 0, 1, 0, struct.pack("<f", 21.5)))


@pytest.mark.parametrize("persistent", [True, False])
async def test_retained_level_is_discarded_on_board_restart(tmp_path, native, persistent):
    async with compact_gateway(tmp_path, native, epoch=persistent) as lab:
        name = "rig/" + DEVICE
        assert (await lab.invoke(name, "set_level", {"value": 42.5}))["state"] == "completed"
        initial = (await lab.client.properties_read(name, "level")).observation
        assert initial.value == 425
        before = lab.bridge.incarnation
        if not persistent:
            await lab.wire.sever()
        await lab.wire.reboot()
        await until(lambda: lab.bridge.ready and lab.bridge.incarnation != before)
        after = (await lab.client.properties_read(name, "level", max_age_ms=30000)).observation
        assert after.epoch != initial.epoch and after.value == 0 and after.sequence == initial.sequence
        assert (await lab.client.properties_read(name, "level")).observation.sequence == after.sequence
        assert len(lab.wire.sent(cp.Read, TO_DEVICE)) == 2


@pytest.mark.parametrize("transaction", [True, False])
@pytest.mark.parametrize("advance", [True, False])
async def test_read_cannot_finish_or_be_retried_in_another_boot(tmp_path, transaction, advance):
    description = copy.deepcopy(BENCH)
    if transaction:
        description["properties"]["temp"]["readEffect"] = "transaction"
    ep = Scripted(cp.digest8_of(description), flags=cp.FLAG_FENCING)
    async with scripted_rig(tmp_path, sidecar=description, scripted=ep) as (client, bridge, _):
        pending = asyncio.create_task(client.properties_read(DEVICE, "temp", fresh=True))
        await until(lambda: ep.of(cp.Read))
        await restart(ep, bridge, advance=advance)
        with pytest.raises(BhmsError) as refused:
            await pending
        assert refused.value.bhms_code == "STALE"
        assert refused.value.may_have_acted is transaction
        if transaction:
            assert refused.value.retry == "never"
        first, = ep.of(cp.Read)
        # Late reply using the original request ID must never populate the new cache.
        valid(ep, first)
        ep.on[cp.Read] = valid
        assert (await client.properties_read(DEVICE, "temp")).observation.value == 21.5
        assert len(ep.of(cp.Read)) == 2


async def test_delayed_unsolicited_value_cannot_be_relabeled_after_reset(tmp_path, monkeypatch):
    async with scripted_rig(tmp_path, sidecar=BENCH) as (client, bridge, ep):
        entered, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original = bridge._publish

        async def delayed(*args):
            entered.set()
            await release.wait()
            await original(*args)
            finished.set()

        monkeypatch.setattr(bridge, "_publish", delayed)
        ep.say(cp.Value(0, 1, cp.Q_VALID, 0, 9, 0, struct.pack("<f", 41.5)), kind=cp.TELEMETRY)
        await until(entered.is_set)
        await restart(ep, bridge)
        release.set()
        await until(finished.is_set)
        ep.on[cp.Read] = valid
        obs = (await client.properties_read(DEVICE, "temp")).observation
        assert obs.value == 21.5 and obs.sequence == 1 and len(ep.of(cp.Read)) == 1


async def test_freshness_requirement_cannot_use_a_previous_boot(tmp_path):
    description = copy.deepcopy(BENCH)
    description["actions"]["set_level"]["requiresFresh"] = [{"property": "temp", "maxAgeMs": 30000}]
    async with scripted_rig(tmp_path, sidecar=description) as (client, bridge, ep):
        ep.on[cp.Read] = valid
        assert (await client.properties_read(DEVICE, "temp")).observation.quality == "valid"
        await restart(ep, bridge)
        ep.on[cp.Read] = lambda e, m: e.say(cp.Value(m.request, m.prop, cp.Q_INVALID, 0, 1, 0))
        with pytest.raises(BhmsError) as refused:
            await client.actions_invoke(DEVICE, "set_level", {"value": 10}, wait_ms=2000)
        assert refused.value.bhms_code == "STALE" and not refused.value.may_have_acted
        assert len(ep.of(cp.Read)) == 2 and not ep.of(cp.Invoke)


async def test_new_board_cannot_verify_an_old_result(tmp_path, monkeypatch):
    description = copy.deepcopy(BENCH)
    description["actions"]["set_level"].update(completionEvidence="measured", verifiedBy=["temp"])
    async with scripted_rig(tmp_path, sidecar=description) as (client, bridge, ep):
        ep.on[cp.Read] = valid
        ep.on[cp.Invoke] = lambda e, m: e.say(cp.Result(m.handle, cp.ST_COMPLETED, cp.EVIDENCE_MEASURED, 0, b"\x01"))
        original = bridge._verify

        async def pause(*args):
            await restart(ep, bridge)
            await original(*args)

        monkeypatch.setattr(bridge, "_verify", pause)
        op = (await client.actions_invoke(DEVICE, "set_level", {"value": 10}, wait_ms=3000,
                                          require={"effect": "verified"})).operation
        assert op.state == "failed" and op.error.bhms_code == "UNVERIFIED" and op.error.may_have_acted
        assert len(ep.of(cp.Invoke)) == 1 and not ep.of(cp.Read)


@pytest.mark.parametrize("kind", ["device.epoch", "device.replaced", "gap"])
async def test_gateway_forgets_only_affected_transactions(tmp_path, kind):
    policy = {**principals(), "reader": {"tokens": [token_digest("read-only")], "scopes": ["read"]}}
    async with rig(tmp_path, ("a", "b"), conformance=True, principals_doc=policy) as r:
        admin = await r.client(token="tok-admin")
        reader = await r.client(token="read-only")
        for source in ("a", "b"):
            lease = (await admin.leases_acquire([source + "/axis-1/motion"], 30000)).lease
            await admin.properties_read(source + "/axis-1", "fifo", fresh=True)
            await admin.leases_release(lease.lease_id)
            assert (await reader.properties_read(source + "/axis-1", "fifo")).observation.value == 1
        peer = r.gateway.upstreams["a"]
        if kind == "gap":
            peer.hooks.events_gap(peer)
        else:
            stamp = r.gateway.catalog.get("a/axis-1").observation_generation
            r.servers["a"].events.append(kind, device_id="axis-1", data={"epoch": 2})
            await until(lambda: r.gateway.catalog.get("a/axis-1").observation_generation != stamp)
        with pytest.raises(BhmsError) as empty:
            await reader.properties_read("a/axis-1", "fifo", max_age_ms=30000)
        assert empty.value.bhms_code == "UNAUTHORIZED"
        assert (await reader.properties_read("b/axis-1", "fifo")).observation.value == 1
        assert r.axes["a"].fifo_reads == r.axes["b"].fifo_reads == 1


async def test_nested_gateway_drops_consumed_sample_without_reading_again(tmp_path):
    from bhms.client import Client
    from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
    from bhms.gateway.compact_bridge import CompactBridge, CompactUpstream
    from bhms.testing.memory import connect_in_process
    from bhms.transport.base import Peer

    description = copy.deepcopy(BENCH)
    description["properties"]["temp"]["readEffect"] = "transaction"
    ep = Scripted(cp.digest8_of(description), flags=cp.FLAG_FENCING)
    ep.on[cp.Read] = valid
    bridge = CompactBridge("bench", "unix:/unused", description, state_dir=tmp_path, opener=ep.open)
    link = UpstreamConfig(name="bench", connector=CompactUpstream(bridge))
    policy = {"reader": {"tokens": [token_digest("read-only")], "scopes": ["read"]}}
    try:
        async with Gateway(GatewayConfig(upstreams=(link,)), memory=True) as inner:
            await until(lambda: inner.catalog.get("bench/bench-rig"))
            up = UpstreamConfig(name="cell", connector=lambda: connect_in_process(inner.rpc))
            config = GatewayConfig(upstreams=(up,), principals=policy)
            async with Gateway(config, memory=True) as outer:
                name = "cell/bench/bench-rig"
                await until(lambda: outer.catalog.get(name))
                peer = Peer("ws", token="read-only")
                async with await Client.from_transport(await connect_in_process(outer.rpc)) as admin, \
                        await Client.from_transport(await connect_in_process(outer.rpc, peer=peer)) as reader:
                    before = (await admin.properties_read(name, "temp", fresh=True)).observation
                    assert (await reader.properties_read(name, "temp")).observation.value == 21.5
                    stamp = outer.catalog.get(name).observation_generation
                    await restart(ep, bridge, advance=False)
                    await until(lambda: outer.catalog.get(name).observation_generation != stamp)
                    with pytest.raises(BhmsError) as empty:
                        await reader.properties_read(name, "temp")
                    assert empty.value.bhms_code == "UNAUTHORIZED" and len(ep.of(cp.Read)) == 1
                    after = (await admin.properties_read(name, "temp", fresh=True)).observation
                    assert after.epoch != before.epoch
                    assert (await reader.properties_read(name, "temp")).observation.epoch == after.epoch
                    assert len(ep.of(cp.Read)) == 2
    finally:
        await ep.close()


@pytest.mark.parametrize("params", [{"max_age_ms": 30000}, {"fresh": True}])
async def test_volatile_boot_without_link_loss_refuses_reused_sequence(tmp_path, native, params):
    async with compact_gateway(tmp_path, native, epoch=False) as lab:
        name = "rig/" + DEVICE
        assert (await lab.invoke(name, "set_level", {"value": 42.5}))["state"] == "completed"
        before = (await lab.client.properties_read(name, "level")).observation
        incarnation = lab.bridge.incarnation
        await lab.wire.reboot()
        with pytest.raises(BhmsError) as refused:
            await lab.client.properties_read(name, "level", **params)
        assert refused.value.bhms_code == "STALE" and not refused.value.may_have_acted
        await until(lambda: lab.bridge.ready and lab.bridge.incarnation != incarnation)
        assert len(lab.wire.sent(cp.Read, TO_DEVICE)) == 2
        after = (await lab.client.properties_read(name, "level", fresh=True)).observation
        assert before.value == 425 and after.value == 0 and before.epoch != after.epoch


async def test_volatile_boot_cannot_use_cached_prerequisite(tmp_path):
    description = copy.deepcopy(BENCH)
    description["actions"]["set_level"]["requiresFresh"] = [{"property": "temp", "maxAgeMs": 30000}]
    ep = Scripted(cp.digest8_of(description), flags=cp.FLAG_FENCING)
    async with scripted_rig(tmp_path, sidecar=description, scripted=ep) as (client, bridge, _):
        ep.on[cp.Read] = valid
        assert (await client.properties_read(DEVICE, "temp")).observation.quality == "valid"
        ep.on[cp.Read] = lambda e, m: e.say(cp.Value(m.request, m.prop, cp.Q_INVALID, 0, 2, 0))
        ep.on[cp.Invoke] = lambda e, m: e.say(cp.Result(m.handle, cp.ST_COMPLETED, 0, 0, b"\x01"))
        with pytest.raises(BhmsError) as refused:
            await client.actions_invoke(DEVICE, "set_level", {"value": 10}, wait_ms=2000)
        assert refused.value.bhms_code == "STALE" and not refused.value.may_have_acted
        assert len(ep.of(cp.Read)) == 2 and not ep.of(cp.Invoke)


async def test_volatile_transaction_retains_without_repeating_and_flags_regression(tmp_path):
    description = copy.deepcopy(BENCH)
    description["properties"]["temp"]["readEffect"] = "transaction"
    ep = Scripted(cp.digest8_of(description), flags=cp.FLAG_FENCING)
    async with scripted_rig(tmp_path, sidecar=description, scripted=ep) as (client, bridge, _):
        ep.on[cp.Read] = lambda e, m: e.say(cp.Value(m.request, m.prop, cp.Q_VALID, 0, 8, 0, struct.pack("<f", 20.5)))
        assert (await client.properties_read(DEVICE, "temp", fresh=True)).observation.value == 20.5
        assert (await client.properties_read(DEVICE, "temp", max_age_ms=30000)).observation.value == 20.5
        assert len(ep.of(cp.Read)) == 1
        ep.on[cp.Read] = valid
        incarnation = bridge.incarnation
        with pytest.raises(BhmsError) as refused:
            await client.properties_read(DEVICE, "temp", fresh=True)
        assert refused.value.bhms_code == "STALE" and refused.value.may_have_acted and refused.value.retry == "never"
        await until(lambda: bridge.ready and bridge.incarnation != incarnation)
        assert len(ep.of(cp.Read)) == 2
