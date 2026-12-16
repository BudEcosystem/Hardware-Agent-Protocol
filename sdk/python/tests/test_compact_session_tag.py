"""Connection continuity for rebooting Compact devices, including commands already on the wire."""
from __future__ import annotations

import asyncio

import pytest
from helpers.compact_rig import BENCH, FAST, compact_rig
from helpers.compact_script import Scripted

from bhms.gateway.compact_bridge import CompactBridge
from bhms.protocol.errors import BhmsError
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY, Wire
from bhms.transport import compact as cp


async def test_persistent_operation_rejoins_on_a_new_link_by_query(tmp_path, native):
    async with compact_rig(tmp_path, native, bridge_kw={"require_session_tag": True}) as lab:
        before = lab.bridge.hello
        lab.wire.drop(TO_GATEWAY, match=lambda m: isinstance(m, cp.Result))
        pending = asyncio.create_task(lab.invoke("set_level", {"value": 13.2}, key="relay"))
        await lab.wait_for(lambda: lab.wire.sent(cp.Result))
        await lab.wire.sever()
        await lab.wait_for(lambda: lab.bridge.ready and lab.bridge.hello is not before)
        after = lab.bridge.hello
        assert after.epoch == before.epoch and after.frame_session != before.frame_session
        result = await pending
        assert result["state"] == "completed", result
        assert lab.endpoint.count("SET ") == len(lab.wire.sent(cp.Invoke, TO_DEVICE)) == 1
        assert any(s.session == after.frame_session and s.message.handle == 1 for s in lab.wire.sent(cp.Query, TO_DEVICE))


@pytest.mark.parametrize("kind", ["read", "write"])
async def test_queued_frame_cannot_cross_silent_reboot_after_other_acquisitions(tmp_path, native, kind):
    async with compact_rig(tmp_path, native, epoch=False, bridge_kw={"require_session_tag": True}) as lab:
        first = (await lab.client.properties_read(lab.device, "level", fresh=True)).observation
        assert first.sequence == 1
        hello = lab.bridge.hello
        assert hello.tagged and hello.nonce and hello.frame_session == hello.nonce << 32 | hello.epoch
        wire = lab.wire
        wire.hold(TO_DEVICE)
        read = kind == "read"
        pending = asyncio.create_task(lab.client.properties_read(lab.device, "level", fresh=True) if read
                                      else lab.invoke("set_level", {"value": 31.7}, key="delayed"))
        try:
            await lab.wait_for(lambda: len(wire.sent(cp.Read)) == 2 if read else wire.sent(cp.Invoke))
            await wire.reboot()
            wire.drop(TO_GATEWAY, 3, match=lambda m: isinstance(m, cp.Value) and m.request >= 60000)
            for i in range(3):
                wire.inject(TO_DEVICE, Wire.frame_for(cp.Read(60000 + i, 1, cp.READ_FRESH), session=1, sequence=i))
            await lab.wait_for(lambda: len(wire.sent(cp.Value)) == 4)
            assert wire.sent(cp.Value)[-1].message.sequence == 3
            assert lab.bridge.hello is hello
            wire.release(TO_DEVICE)
            if read:
                with pytest.raises(BhmsError) as refused:
                    await pending
                assert refused.value.bhms_code == "STALE"
            else:
                result = await pending
                assert result["error"]["bhmsCode"] == "STALE" and result["error"]["mayHaveActed"] is False
            await lab.wait_for(lambda: lab.bridge.ready and lab.bridge.hello is not hello)
            assert lab.bridge.hello.epoch == hello.epoch and lab.bridge.hello.frame_session != hello.frame_session
            assert any(s.message.code == cp.E_SESSION_MISMATCH for s in wire.sent(cp.Error))
            assert not lab.endpoint.count("SET ") and len(wire.sent(cp.Invoke)) == int(not read)
            current = (await lab.client.properties_read(lab.device, "level", fresh=True)).observation
            assert current.epoch != first.epoch and current.sequence == 4 and current.value == 0
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.parametrize("response", ["legacy-v3", "legacy-v2", "wrong-header", "unsupported"])
@pytest.mark.parametrize("required", [True, False])
async def test_policy_and_header_check_on_older_or_inconsistent_peers(tmp_path, response, required):
    ep = Scripted(cp.digest8_of(BENCH))

    def answer(endpoint, req):
        if req.version == 3 and response == "unsupported":
            endpoint.say(cp.Error(cp.HELLO_REQ, 0, cp.E_UNSUPPORTED, 2))
            return
        endpoint.say(cp.Hello(endpoint.flags, endpoint.digest8, endpoint.epoch, req.nonce, 0, 4, 2, ep.max_args,
                              version=2 if response == "legacy-v2" else req.version,
                              v3_caps=cp.V3_SESSION_TAG if response == "wrong-header" else 0))

    ep.on[cp.HelloReq] = answer
    bridge = CompactBridge("rig", "unix:/unused", BENCH, state_dir=tmp_path, opener=ep.open, timing=FAST,
                           prefer_v3=True, require_session_tag=required)
    try:
        await bridge.start()
        if required or response == "wrong-header":
            with pytest.raises(BhmsError) as refusal:
                await asyncio.wait_for(bridge.wait_hello(), 3)
            assert refusal.value.bhms_code == "PRECONDITION_FAILED"
            assert not bridge.ready and bridge.device is None
        else:
            await asyncio.wait_for(bridge.wait_hello(), 3)
            assert bridge.hello.frame_session == ep.epoch and not bridge.hello.tagged
            assert bridge.hello.version == (3 if response == "legacy-v3" else 2)
        requests = ep.of(cp.HelloReq)
        assert requests[0].flags & cp.HELLO_SESSION_TAG and requests[0].nonce
        if required:
            assert all(r.version == 3 for r in requests)
        else:
            assert all(not r.flags & cp.HELLO_SESSION_TAG for r in requests if r.version == 2)
    finally:
        await bridge.close()
        await ep.close()


async def test_tagged_hold_stop_and_new_session(tmp_path, native):
    async with compact_rig(tmp_path, native, bridge_kw={"require_session_tag": True}) as lab:
        first = lab.bridge.hello
        assert (await lab.bridge.send_hold(1, 0)).resource_mask == 1
        stop, = (await lab.client.stop("test", scope="all", wait_ms=3000)).stops
        assert stop.outcome == "confirmed"
        for kind in (cp.Hold, cp.HoldAck, cp.Stop, cp.StopAck):
            assert lab.wire.sent(kind)[-1].session == first.frame_session
        lab.bridge.next_handle = 65000
        op = await lab.invoke("set_level", {"value": 1.0})
        assert op["state"] == "completed", op
        second = lab.bridge.hello
        assert second.tagged and second.epoch == first.epoch + 1 and second.nonce != first.nonce
        assert lab.wire.sent(cp.Invoke)[-1].session == second.frame_session
        assert lab.wire.sent(cp.HelloReq)[-1].message.flags == cp.HELLO_SESSION_TAG | cp.HELLO_NEW_SESSION


def test_hello_lengths_match_versions():
    v2 = cp.Hello(0, bytes(8), 1, 2, 0, 4, 2, 32).encode()
    v3 = cp.Hello(0, bytes(8), 1, 2, 0, 4, 2, 32, version=3).encode()
    for payload in (v2 + b"\x00\x00", v3[:24]):
        with pytest.raises(cp.CompactError):
            cp.decode(payload)


async def test_delayed_result_before_reconnect_hello_cannot_complete_reused_handle(tmp_path, native):
    async with compact_rig(tmp_path, native, bridge_kw={"require_session_tag": True}) as lab:
        assert (await lab.invoke("set_level", {"value": 1.0}))["state"] == "completed"
        old = lab.wire.sent(cp.Result, TO_GATEWAY)[-1]
        assert old.message.handle == 1
        lab.bridge.next_handle = 65000  # NEW_SESSION will reset handles
        lab.wire.drop(TO_DEVICE, match=lambda m: isinstance(m, cp.Invoke))
        pending = asyncio.create_task(lab.invoke("set_level", {"value": 2.0}, key="next"))
        await lab.wait_for(lambda: len(lab.wire.sent(cp.Invoke, TO_DEVICE)) == 2)
        new = lab.wire.sent(cp.Invoke, TO_DEVICE)[-1]
        assert not new.delivered and new.message.handle == 1 and new.session != old.session
        lab.wire.hold(TO_GATEWAY)
        await lab.wire.sever()
        await lab.wait_for(lambda: len(lab.wire.sent(cp.Hello, TO_GATEWAY)) >= 3)
        # A delayed result from the old boot arrives while the new connection
        # is still waiting for its own HELLO. No reading or write can rely on it.
        lab.wire.inject(TO_GATEWAY, old.wire)
        lab.wire.release(TO_GATEWAY)
        op = await pending
        assert op["state"] == "completed", op
        assert lab.endpoint.count("SET 20 ") == 1
        assert (await lab.client.properties_read(lab.device, "level", fresh=True)).observation.value == 20
