"""Guarded native pod, switched hub/loader rail, real BHMS action and passive inspection."""

import asyncio
import hashlib
import json
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
import tempfile
import time
import unittest

from bhms.client import Client
from .gateway import Commission, device_server
from .hub.fixture import native_fixture
from .hub.load_fixture import plant_snapshot
from .link import Mode, Op


@asynccontextmanager
async def guarded(axis=3, register=True, guarded_hardware=True):
    async with AsyncExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        fixture = stack.enter_context(
            native_fixture(clutch_axes=(axis,) if guarded_hardware else ())
        )
        port = fixture.connection.port(axis)
        initial = port.read()
        profile = Commission(
            f"AX{axis:02d}",
            initial.uid,
            initial.boot,
            initial.owner,
            initial.encoder,
            initial.invalid_edges,
            0,
            -1000,
            1000,
            1,
            4,
            500,
            clutch_epoch=0 if register else None,
        )
        server, _ = device_server(
            port, profile, tmp / "state", simulated=True, switched_supply=True
        )
        stack.push_async_callback(server.close)
        uri = "unix:" + str(tmp / "pod.sock")
        listener = await server.listen(uri)
        stack.push_async_callback(listener.close)
        client = await stack.enter_async_context(await Client.connect(uri, strict=True))
        name = f"triact-ax{axis:02d}"
        lease = (await client.leases_acquire([name], 30000)).lease.lease_id

        async def observe(prop="clutch_state"):
            return (
                await client.properties_read(name, prop, fresh=True)
            ).observation.value

        async def move(n, key):
            return await client.actions_invoke(
                name,
                "move_relative",
                {"pulses": n},
                operation_key=key,
                lease_id=lease,
                wait_ms=6000,
            )

        yield fixture, port, observe, move


async def wait_for(observe, state):
    for _ in range(70):
        result = await observe()
        if result["clutch_state"] == state:
            return result
        await asyncio.sleep(0.005)
    raise AssertionError(f"No {state} observation: {result}")


class NativeClutch(unittest.IsolatedAsyncioTestCase):
    async def test_motion_and_no_motion_manual_renewal(self):
        async with guarded() as (fixture, port, observe, move):
            initial = await wait_for(observe, "engaged")
            self.assertEqual((initial["clutch_epoch"], initial["vm_mv"]), (0, 0))
            result = await move(24, "forward")
            self.assertEqual(result.operation.state, "completed", result)
            good = await observe("commissioned_state")
            self.assertTrue(good["reference_valid"])
            fixture.set_clutch(3, "released")
            opened = await wait_for(observe, "released")
            self.assertGreater(opened["clutch_epoch"], 0)
            fixture.set_clutch(3, "engaged")
            closed = await wait_for(observe, "engaged")
            self.assertEqual(closed["encoder_edges"], good["encoder_edges"])
            self.assertFalse((await observe("commissioned_state"))["reference_valid"])
            self.assertEqual(
                (await move(-24, "old-registration")).operation.state, "failed"
            )
            self.assertFalse(port.read().permit)

    async def test_lost_during_powered_motion(self):
        async with guarded() as (fixture, port, observe, move):
            await wait_for(observe, "engaged")
            action = asyncio.create_task(move(300, "take-over"))
            for _ in range(250):
                if plant_snapshot(fixture.plants[3])["emitted_steps"] > 10:
                    break
                await asyncio.sleep(0.005)
            else:
                self.fail("native first step missing")
            fixture.set_clutch(3, "released")
            self.assertEqual((await action).operation.state, "failed")
            opened = await wait_for(observe, "released")
            self.assertFalse(opened["motor_permit"])
            fixture.set_clutch(3, "released", hand_pulses=20)
            self.assertEqual(opened["vm_mv"], 0)
            halted = plant_snapshot(fixture.plants[3])
            self.assertLess(halted["emitted_steps"], 300)
            await asyncio.sleep(0.025)
            self.assertEqual(
                plant_snapshot(fixture.plants[3])["emitted_steps"],
                halted["emitted_steps"],
            )
            self.assertEqual((port.read().mode, port.read().fault), (Mode.TRIPPED, 6))
            fixture.set_clutch(3, "engaged")
            await wait_for(observe, "engaged")
            self.assertFalse((await observe("commissioned_state"))["reference_valid"])

    async def test_excursion_in_gap_between_passive_read_and_claim(self):
        async with guarded() as (fixture, port, observe, move):
            await wait_for(observe, "engaged")
            wire = port.exchange

            def release_and_return(request):
                if request.op == Op.CLAIM:
                    fixture.set_clutch(3, "released")
                    time.sleep(0.012)
                    fixture.set_clutch(3, "engaged")
                    time.sleep(0.012)
                return wire(request)

            port.exchange = release_and_return
            op = await move(28, "aba-during-claim")
            self.assertEqual(op.operation.state, "failed")
            current = await observe()
            self.assertGreater(current["clutch_epoch"], 0)
            self.assertEqual(current["encoder_edges"], 0)
            self.assertFalse(current["motor_permit"])
            self.assertEqual(current["vm_mv"], 0)
            self.assertEqual(plant_snapshot(fixture.plants[3])["emitted_steps"], 0)
            self.assertFalse((await observe("commissioned_state"))["reference_valid"])

    async def test_idle_encoder_return_and_bad_witnesses(self):
        async with guarded(axis=9) as (fixture, port, observe, move):
            await wait_for(observe, "engaged")
            fixture.set_clutch(9, "engaged", hand_pulses=30)
            await asyncio.sleep(0.015)
            fixture.set_clutch(9, "engaged", hand_pulses=0)
            await asyncio.sleep(0.015)
            now = await observe()
            self.assertEqual(now["encoder_edges"], 0)
            self.assertGreaterEqual(now["clutch_epoch"], 2)
            for position, expected in [
                ("transition", "transition"),
                ("invalid", "invalid"),
                ("engaged_stuck_high", "invalid"),
                ("released_stuck_high", "invalid"),
            ]:
                fixture.set_clutch(9, position)
                self.assertFalse((await wait_for(observe, expected))["motor_permit"])
            self.assertEqual(
                (await move(10, "stale-after-return")).operation.state, "failed"
            )
            self.assertEqual(plant_snapshot(fixture.plants[9])["emitted_steps"], 0)

    async def test_guarded_profile_on_original_board_and_unguarded_claim_on_revised(
        self,
    ):
        for register, hardware in [(True, False), (False, True)]:
            async with guarded(register=register, guarded_hardware=hardware) as (
                fixture,
                port,
                observe,
                move,
            ):
                expected = "engaged" if hardware else "unsupported"
                await wait_for(observe, expected)
                self.assertFalse(
                    (await observe("commissioned_state"))["reference_valid"]
                )
                self.assertEqual(
                    (await move(12, "mismatched")).operation.state, "failed"
                )
                self.assertEqual(plant_snapshot(fixture.plants[3])["emitted_steps"], 0)
                self.assertEqual(fixture.connection.info().active, 0)


async def checkout():
    root = Path(__file__).resolve().parent
    result = {
        "evidence": "Simulated dual optical input/shaft via native nine-pod and hub binaries and public BHMS. No physical detector was attached."
    }
    paths = [
        "build/pod-emulator",
        "build/hub-emulator",
        "clutch.h",
        "pod.c",
        "pod.h",
        "wire.c",
        "emulator.c",
        "link.py",
        "gateway.py",
        "hub/fixture.py",
        "hub/native.c",
    ]
    async with guarded() as (fixture, port, observe, move):
        # Opening the native fixture builds the emulator that this run exercises.
        result["sha256"] = {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in paths
        }
        result["initial"] = await wait_for(observe, "engaged")
        done = (await move(24, "checkout-complete")).operation
        assert done.state == "completed", done
        result["successful_move"] = {
            "operation_id": done.operation_id,
            "state": done.state,
            "commissioned": await observe("commissioned_state"),
        }
        action = asyncio.create_task(move(300, "checkout-takeover"))
        for _ in range(300):
            if plant_snapshot(fixture.plants[3])["emitted_steps"] >= 42:
                break
            await asyncio.sleep(0.003)
        else:
            raise AssertionError("No native pulse train")
        fixture.set_clutch(3, "released")
        interrupted = (await action).operation
        assert interrupted.state == "failed", interrupted
        halted = plant_snapshot(fixture.plants[3])
        result["during_takeover"] = {
            "operation_id": interrupted.operation_id,
            "state": interrupted.state,
            "fork": await wait_for(observe, "released"),
            "plant": halted,
            "pod_fault": port.read().fault,
        }
        fixture.set_clutch(3, "released", hand_pulses=30)
        await asyncio.sleep(0.015)
        result["hand_rotation"] = await observe()
        fixture.set_clutch(3, "engaged", hand_pulses=0)
        await wait_for(observe, "engaged")
        again = (await move(-24, "checkout-after-return")).operation
        final = await observe("commissioned_state")
        assert (
            again.state == "failed"
            and not final["reference_valid"]
            and not final["motor_permit"]
            and final["vm_mv"] == 0
        )
        assert (
            plant_snapshot(fixture.plants[3])["emitted_steps"]
            == halted["emitted_steps"]
        )
        result["handback"] = {
            "operation_id": again.operation_id,
            "state": again.state,
            "commissioned": final,
            "emitted_steps": halted["emitted_steps"],
        }
    return result


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--receipt":
        path = Path(sys.argv[2])
        path.write_text(json.dumps(asyncio.run(checkout()), indent=2) + "\n")
    else:
        unittest.main()
