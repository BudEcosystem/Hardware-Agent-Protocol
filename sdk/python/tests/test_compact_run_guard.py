"""Guarded motion against a native C board over a fault-injecting wire."""
from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest
from helpers.compact_rig import BENCH, compact_rig

from bhms.protocol.types.devices import ActionDescription
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY
from bhms.transport import compact as cp

GUARDED = deepcopy(BENCH)
GUARDED["actions"]["move"]["onLeaseLoss"] = "hold"
GUARDED["actions"]["move"]["compact"]["runGuardMs"] = 750
MOVE = {"duration_ms": 2500, "target": 4.5}


def rig(tmp_path, native, *args):
    return compact_rig(tmp_path, native, sidecar=GUARDED, args=("--run-guard", *args))


def test_wire_and_layout():
    for msg, raw in (
        (cp.RunChallenge(0x1234, 0x87654321, 3, 750), "8734122143658703000000ee02"),
        (cp.RunPermit(0x1234, 0x87654321, 3, 500), "0834122143658703000000f401"),
        (cp.GuardTrip(0x1234, 0x87654321, 1), "8834122143658701"),
        (cp.Invoke(0x1234, 2, b"", 0x87654321, 500, True), "0934120221436587f401"),
    ):
        assert cp.decode(bytes.fromhex(raw)) == msg
        assert msg.encode().hex() == raw
        with pytest.raises(cp.CompactError):
            cp.decode(msg.encode()[:-1])
        if not isinstance(msg, cp.Invoke):
            with pytest.raises(cp.CompactError):
                cp.decode(msg.encode() + b"0")
            with pytest.raises(cp.CompactError):
                cp.decode(msg.encode()[:1] + bytes(len(msg.encode()) - 1))
    assert cp.layouts_from_description(GUARDED).actions["move"].run_guard_ms == 750
    assert not cp.layout_problems(GUARDED)
    for change in ({"requiresLease": False}, {"onLeaseLoss": "finish"}, {"runGuardMs": 99},
                   {"runGuardMs": True}, {"runGuardMs": 60001}):
        bad = deepcopy(GUARDED)
        act = bad["actions"]["move"]
        (act["compact"] if "runGuardMs" in change else act).update(change)
        with pytest.raises(cp.CompactError):
            cp.layouts_from_description(bad)
        with pytest.raises(ValueError):
            ActionDescription.model_validate(act)
        assert cp.layout_problems(bad)


async def test_missing_handler_refused_without_sending(tmp_path, native):
    async with rig(tmp_path, native, "--no-hold") as lab:
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease)
        assert op["error"]["bhmsCode"] == "UNSUPPORTED" and op["effect"] == "none"
        assert not lab.wire.sent(cp.Invoke) and not lab.endpoint.count("MOVE-start")


async def test_missing_first_permit_never_starts(tmp_path, native):
    async with rig(tmp_path, native) as lab:
        assert lab.bridge.hello.run_guard
        lab.wire.drop(TO_DEVICE, 100, match=lambda m: isinstance(m, cp.RunPermit))
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease)
        assert op["state"] == "failed" and op["effect"] == "none", op
        assert len(lab.wire.sent(cp.RunPermit)) >= 2
        lab.wire.inject(TO_DEVICE, lab.wire.sent(cp.RunPermit)[0].wire)
        lab.wire.inject(TO_DEVICE, lab.wire.sent(cp.Invoke)[0].wire)
        await lab.wait_for(lambda: len(lab.wire.sent(cp.Result)) >= 2)
        assert not lab.endpoint.count("MOVE-start") and not lab.endpoint.count("MOVE-hold ")


@pytest.mark.parametrize("fault", ["permit", "challenge", "release", "hold-failed"])
async def test_guard_acts_locally_even_with_other_traffic(tmp_path, native, fault):
    args = ("--fail-hold",) if fault == "hold-failed" else ()
    async with rig(tmp_path, native, *args) as lab:
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-start"))
        first, = lab.wire.sent(cp.RunPermit)
        if fault == "challenge":
            lab.wire.drop(TO_GATEWAY, 100, match=lambda m: isinstance(m, cp.RunChallenge))
        elif fault == "release":
            lab.wire.drop(TO_DEVICE, match=lambda m: isinstance(m, cp.Hold))
            await lab.client.leases_release(lease["leaseId"])
        else:
            lab.wire.drop(TO_DEVICE, 100, match=lambda m: isinstance(m, cp.RunPermit))
        await lab.wait_for(lambda: len(lab.wire.sent(cp.RunChallenge)) >= 2)
        lab.wire.inject(TO_DEVICE, first.wire)
        lab.wire.inject(TO_DEVICE, lab.wire.sent(cp.Invoke)[0].wire)
        await lab.wait_for(lambda: lab.wire.sent(cp.GuardTrip), timeout=1.5)
        oid = op["operationId"]

        async def trip_event():
            return [e for e in (await lab.client.events_read(types=["device.fault"])).events
                    if e.data.get("code") == "RUN_GUARD_EXPIRED"]

        event, = await lab.wait_for(trip_event, timeout=1.5)
        assert event.operation_id == oid and event.data["holdReported"] == (fault != "hold-failed")
        assert lab.endpoint.count("MOVE-start") == 1 and not lab.endpoint.count("MOVE-done")
        if fault == "hold-failed":
            assert event.severity == "error" and lab.endpoint.count("MOVE-hold-failed") == 1
            assert not lab.endpoint.count("MOVE-hold ")
            assert (await lab.operation(oid))["state"] != "canceled"
            await lab.client.stop("cleanup", scope="all", wait_ms=2000)
        else:
            assert lab.endpoint.count("MOVE-hold ") == 1
            final = await lab.operation(oid)
            if fault == "release":
                assert final["error"]["bhmsCode"] == "LEASE_EXPIRED"
                assert len(lab.wire.sent(cp.RunPermit)) == 1
            else:
                assert final["state"] == "canceled", final


async def test_short_outage_and_same_boot_reconnect(tmp_path, native):
    async with rig(tmp_path, native) as lab:
        lease = await lab.lease("bench-rig/axis")
        session = lab.bridge.hello.frame_session
        lab.wire.drop(TO_DEVICE, match=lambda m: isinstance(m, cp.RunPermit))
        op = await lab.invoke("move", {**MOVE, "duration_ms": 1450}, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-start"))
        await lab.wire.sever()
        await lab.wait_for(lambda: lab.bridge.ready and lab.bridge.hello.frame_session != session)
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-done"), timeout=3)
        await asyncio.sleep(0.1)
        assert (await lab.operation(op["operationId"]))["state"] == "completed"
        assert lab.endpoint.count("MOVE-start") == 1 and not lab.endpoint.count("MOVE-hold ")
        assert any(s.session != session and s.message.round > 1 for s in lab.wire.sent(cp.RunPermit))


async def test_permit_capped_by_lease_then_renewed(tmp_path, native):
    async with rig(tmp_path, native) as lab:
        lease = await lab.lease("bench-rig/axis", ttl_ms=1000)
        op = await lab.invoke("move", {**MOVE, "duration_ms": 1500}, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: len(lab.wire.sent(cp.RunPermit)) >= 2)
        assert lab.wire.sent(cp.RunPermit)[1].message.duration_ms < 750
        await lab.client.leases_renew(lease["leaseId"], 30000)
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-done"))
        assert lab.wire.sent(cp.RunPermit)[-1].message.duration_ms == 750
        assert (await lab.operation(op["operationId"]))["state"] == "completed"


async def test_bridge_exit_with_live_board(tmp_path, native):
    async with rig(tmp_path, native) as lab:
        lease = await lab.lease("bench-rig/axis")
        await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-start"))
        lab.wire.hold(TO_DEVICE)
        await lab.client.close()
        await lab.bridge.close()
        await lab.wait_for(lambda: lab.endpoint.count("MOVE-hold "), timeout=1.5)
        assert not lab.endpoint.count("MOVE-done") and not lab.endpoint.count("MOVE-cancel")


@pytest.mark.parametrize("command", ["release", "stop", "cancel"])
async def test_delayed_first_permission_cannot_undo_interruption(tmp_path, native, command):
    async with rig(tmp_path, native) as lab:
        lab.wire.drop(TO_DEVICE, 50, match=lambda m: isinstance(m, cp.RunPermit))
        lease = await lab.lease("bench-rig/axis")
        op = await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.wire.sent(cp.RunPermit))
        delayed = lab.wire.sent(cp.RunPermit)[0]
        if command == "release":
            await lab.client.leases_release(lease["leaseId"])
            await lab.wait_for(lambda: lab.wire.sent(cp.HoldAck))
        elif command == "stop":
            await lab.client.stop("interrupted", scope="all", wait_ms=2000)
        else:
            await lab.client.operations_cancel(op["operationId"])
        await lab.wait_for(lambda: lab.wire.sent(cp.Result))
        prior = len(lab.wire.sent(cp.Result))
        lab.wire.inject(TO_DEVICE, delayed.wire)
        lab.wire.inject(TO_DEVICE, lab.wire.sent(cp.Invoke)[0].wire)
        await lab.wait_for(lambda: len(lab.wire.sent(cp.Result)) > prior)
        assert lab.wire.sent(cp.Result)[-1].message.state in (cp.ST_CANCELED, cp.ST_REJECTED)
        assert not lab.endpoint.count("MOVE-start") and not lab.endpoint.count("MOVE-cancel")


async def test_natural_lease_expiry_without_hold_delivery(tmp_path, native):
    async with rig(tmp_path, native) as lab:
        lease = await lab.lease("bench-rig/axis", ttl_ms=1000)
        lab.wire.drop(TO_DEVICE, 10, match=lambda m: isinstance(m, cp.Hold))
        op = await lab.invoke("move", MOVE, lease=lease, wait_ms=0)
        await lab.wait_for(lambda: lab.wire.sent(cp.GuardTrip), timeout=2)
        assert lab.endpoint.count("MOVE-start") == lab.endpoint.count("MOVE-hold ") == 1
        assert not lab.endpoint.count("MOVE-done")
        grants = lab.wire.sent(cp.RunPermit)
        assert len(grants) > 1 and grants[-1].message.duration_ms < grants[0].message.duration_ms
        await lab.wait_for(lambda: lab.wire.sent(cp.Result))
        final = (await lab.client.operations_wait(op["operationId"], 2000)).operation
        # The board deadline starts at challenge issue. It can preempt the lease timer.
        assert final.state == "canceled" or (final.state == "failed" and final.error.bhms_code == "LEASE_EXPIRED")
