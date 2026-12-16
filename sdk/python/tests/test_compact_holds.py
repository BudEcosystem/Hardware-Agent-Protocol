"""BHMS-LSE-012 through the Compact gateway, including missing and late acknowledgements."""
from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest
from helpers.compact_rig import BENCH, compact_rig

from bhms.protocol.errors import BhmsError
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY, Wire
from bhms.transport import compact as cp

HELD = deepcopy(BENCH)
HELD["actions"]["move"]["onLeaseLoss"] = "hold"
MOVE = {"duration_ms": 3000, "target": 4.5}


def test_exact_layouts():
    request = cp.Hold(0, 0x87654321, 0x1234)
    ack = cp.HoldAck(4, cp.HOLD_REPORTED, 0x1234)
    assert request.encode().hex() == "0700214365873412"
    assert ack.encode().hex() == "8604013412"
    for msg in (request, ack):
        assert cp.decode(msg.encode()) == msg
        for bad in (msg.encode()[:-1], msg.encode() + b"\0", msg.encode()[:-2] + b"\0\0"):
            with pytest.raises(cp.CompactError):
                cp.decode(bad)


async def test_no_handler_refuses_before_actuation(tmp_path, native):
    async with compact_rig(tmp_path, native, sidecar=HELD, args=("--lease-hold", "--no-hold")) as lab:
        assert not lab.bridge.hello.v3_caps & (cp.V3_HOLD | cp.V3_HOLD_HANDLE)
        assert await lab.bridge.send_hold(1, 5) is None
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease)
        assert op["error"]["bhmsCode"] == "UNSUPPORTED" and op["effect"] == "none", op
        assert not lab.wire.sent(cp.Invoke) and not lab.wire.sent(cp.Hold)


async def test_explicit_holds_do_not_cross_deliver_or_wrap(tmp_path, native):
    async with compact_rig(tmp_path, native, bridge_kw={"prefer_v3": True}) as lab:
        a, b = await asyncio.gather(lab.bridge.send_hold(1, 1), lab.bridge.send_hold(2, 2))
        assert a == cp.HoldAck(1, cp.HOLD_REPORTED)
        assert b == cp.HoldAck(2, cp.HOLD_UNCONFIRMED)
        for args in ((-1, 1), (0, 1), (257, 1), (1, -1), (1, 2**32), (True, 1)):
            with pytest.raises(ValueError):
                await lab.bridge.send_hold(*args)
        assert len(lab.wire.sent(cp.Hold)) == 2
        with pytest.raises(BhmsError, match="FENCED"):
            await lab.bridge.send_hold(1, 0)


@pytest.mark.parametrize("fault", ["wrong-mask", "wrong-status", "timeout"])
async def test_ambiguous_legacy_reply(tmp_path, native, fault):
    async with compact_rig(tmp_path, native, bridge_kw={"prefer_v3": True}) as lab:
        session = lab.bridge.hello.frame_session
        lab.wire.drop(TO_GATEWAY, match=lambda m: isinstance(m, cp.HoldAck))
        task = asyncio.create_task(lab.bridge.send_hold(1, 1))
        await lab.wait_for(lambda: lab.wire.sent(cp.Hold, TO_DEVICE))
        if fault != "timeout":
            ack = cp.HoldAck(2, 1) if fault == "wrong-mask" else cp.HoldAck(1, 99)
            lab.wire.inject(TO_GATEWAY, Wire.frame_for(ack, session, kind=cp.STATUS_KIND))
        with pytest.raises(asyncio.TimeoutError if fault == "timeout" else BhmsError):
            await task
        await lab.wait_for(lambda: lab.bridge.ready and lab.bridge.hello.frame_session != session)
        assert (await lab.bridge.send_hold(1, 2)).status == cp.HOLD_REPORTED


@pytest.mark.parametrize("drop", [None, cp.HoldAck, cp.Hold])
async def test_lease_end_reports_only_what_the_board_acknowledged(tmp_path, native, drop):
    async with compact_rig(tmp_path, native, sidecar=HELD, args=("--lease-hold",)) as lab:
        assert lab.bridge.hello.hold_handle
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.wire.sent(cp.Status))
        if drop:
            lab.wire.drop(TO_DEVICE if drop is cp.Hold else TO_GATEWAY, match=lambda m: isinstance(m, drop))
        await lab.client.leases_release(lease["leaseId"])
        oid = op["operationId"]
        await lab.wait_for(lambda: lab.wire.sent(cp.Hold))
        hold, = lab.wire.sent(cp.Hold)
        invoke, = lab.wire.sent(cp.Invoke)
        assert hold.message == cp.Hold(0, invoke.message.fence, invoke.message.handle)
        assert hold.session == invoke.session
        assert not lab.wire.sent(cp.Cancel)

        async def evidence():
            current = await lab.operation(oid)
            return any("HOLD" in h.get("detail", "") and h["kind"] == "evidence" for h in current["history"])

        await lab.wait_for(evidence)
        final = await lab.operation(oid)
        assert final["state"] == "failed" and final["error"]["bhmsCode"] == "LEASE_EXPIRED"
        assert final["error"]["mayHaveActed"] and "unconfirmed" in final["error"]["message"]
        faults = (await lab.client.events_read(types=["device.fault"])).events
        if drop is None:
            assert not faults
            assert any("reported HOLD" in h.get("detail", "") for h in final["history"])
        else:
            fault, = faults
            assert fault.operation_id == oid and fault.data["code"] == "HOLD_UNCONFIRMED"
        if drop is cp.Hold:
            assert not lab.endpoint.count("MOVE-hold")
            await lab.client.stop("cleanup", scope="all", wait_ms=2000)
        else:
            await lab.wait_for(lambda: lab.endpoint.count("MOVE-hold"))
            assert lab.endpoint.count("MOVE-hold") == 1
        assert not lab.endpoint.count("MOVE-cancel") and not lab.endpoint.count("MOVE-done")


async def test_lease_loss_after_same_boot_reconnect(tmp_path, native):
    async with compact_rig(tmp_path, native, sidecar=HELD, args=("--lease-hold",)) as lab:
        before = lab.bridge.hello
        lease = await lab.lease("bench-rig/axis")
        await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.wire.sent(cp.Status))
        await lab.wire.sever()
        await lab.wait_for(lambda: lab.bridge.ready and lab.bridge.hello is not before)
        after = lab.bridge.hello
        assert before.epoch == after.epoch and before.frame_session != after.frame_session
        await lab.client.leases_release(lease["leaseId"])
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-hold"), timeout=1.5)
        req, = lab.wire.sent(cp.Hold)
        inv, = lab.wire.sent(cp.Invoke)
        assert req.session == after.frame_session and req.message.handle == inv.message.handle
        assert not lab.wire.sent(cp.Cancel)


async def test_wrong_handle_reply_cannot_hide_missing_ack(tmp_path, native):
    async with compact_rig(tmp_path, native, sidecar=HELD, args=("--lease-hold",)) as lab:
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.wire.sent(cp.Status))
        lab.wire.drop(TO_GATEWAY, match=lambda m: isinstance(m, cp.HoldAck))
        await lab.client.leases_release(lease["leaseId"])
        await lab.wait_for(lambda: lab.wire.sent(cp.HoldAck))
        hold, = lab.wire.sent(cp.Hold)
        for other in (None, hold.message.handle + 1):
            unrelated = cp.HoldAck(1, cp.HOLD_REPORTED, other)
            lab.wire.inject(TO_GATEWAY, Wire.frame_for(unrelated, hold.session, kind=cp.STATUS_KIND))

        async def faults():
            return (await lab.client.events_read(types=["device.fault"])).events

        fault, = await lab.wait_for(faults, timeout=2)
        assert fault.operation_id == op["operationId"] and fault.data["code"] == "HOLD_UNCONFIRMED"
        assert lab.endpoint.count("MOVE-hold") == 1
