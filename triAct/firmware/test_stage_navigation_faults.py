"""Exercise fault boundaries through a leased, installed BHMS stage endpoint."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from bhms.client import Client
from triAct.console.test_field_optics import installed_field
from triAct.console.test_stage_position import navigation_setup
from .hub.load_fixture import plant_snapshot
from .link import Op, Request
from .test_gateway_play import LOAD


@asynccontextmanager
async def staged():
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        load = replace(LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1)

        async def setup(*args):
            actor, options = await navigation_setup(*args)
            actors.append(actor)
            return actor, options

        actors = []
        field, *_ = await installed_field(
            stack,
            root,
            drive_loads={3: load, 4: load},
            clutch_axes=(3, 4),
            load_slide=False,
            stage_navigation_setup=setup,
        )
        client = await stack.enter_async_context(
            await Client.connect("unix:" + str(root / "ports/AX03"), strict=True)
        )
        node = "triact-ax03"
        lease = (await client.leases_acquire([node], 30000)).lease.lease_id

        async def request(key, target, wait=6000):
            op = (
                await client.actions_invoke(
                    node,
                    "approach_stage_coordinate",
                    {"target_mm": target, "tolerance_mm": 0.35},
                    operation_key=key,
                    lease_id=lease,
                    wait_ms=wait,
                )
            ).operation
            if wait:
                while not op.settled:
                    op = (await client.operations_wait(op.operation_id, 250)).operation
            return op

        yield actors[0], field.rack, request, client


class NavigationFaults(unittest.IsolatedAsyncioTestCase):
    async def test_peer_excursion_returns_to_same_position_without_authorizing_motor(
        self,
    ):
        asyncio.get_running_loop().set_debug(False)
        async with staged() as (nav, rack, command, _):
            capture = nav.angle

            async def net_zero(*args):
                result = await capture(*args)
                rack.set_clutch(4, "released")
                await asyncio.sleep(0.015)
                rack.set_clutch(4, "engaged")
                await asyncio.sleep(0.015)
                return result

            with patch.object(nav, "angle", net_zero):
                op = await command("peer-epoch", 0.8)
            self.assertEqual(op.state, "failed", op)
            self.assertEqual(op.effect, "none", op)
            self.assertEqual(plant_snapshot(rack.plants[3])["emitted_steps"], 0)
            self.assertEqual(rack.connection.info().active, 0)

    async def test_late_image_refuses_even_when_coordinate_already_in_tolerance(self):
        asyncio.get_running_loop().set_debug(False)
        async with staged() as (nav, rack, command, _):
            take = nav.carriage

            async def slow(*args):
                observed = await take(*args)
                await asyncio.sleep(nav.travel["max_observation_age_ms"] / 1000 + 0.03)
                return observed

            with patch.object(nav, "carriage", slow):
                op = await command("expired-noop", 0)
            self.assertEqual(op.state, "failed", op)
            self.assertEqual(plant_snapshot(rack.plants[3])["emitted_steps"], 0)
            self.assertEqual(rack.connection.info().active, 0)

    async def test_cancel_during_measured_phase_probe_drops_the_rail(self):
        asyncio.get_running_loop().set_debug(False)
        async with staged() as (_, rack, command, client):
            port = rack.connection.port(3)
            for detent in ("released", "engaged"):
                rack.set_clutch(3, detent)
                async with asyncio.timeout(2):
                    while True:
                        status = await asyncio.to_thread(
                            port.exchange,
                            Request(Op.READ, sequence=secrets.randbits(32), a=82),
                        )
                        if status.clutch_state == detent:
                            break
                        await asyncio.sleep(0.002)
            op = await command("cancel-probe", 1.1, 0)
            async with asyncio.timeout(6):
                while not plant_snapshot(rack.plants[3])["emitted_steps"]:
                    op = (await client.operations_get(op.operation_id)).operation
                    self.assertFalse(op.settled, op)
                    await asyncio.sleep(0.001)
            await client.operations_cancel(
                op.operation_id, reason="Fixture cancellation after a driven step"
            )
            async with asyncio.timeout(6):
                while not op.settled:
                    op = (await client.operations_wait(op.operation_id, 150)).operation
            self.assertNotEqual(op.state, "completed", op)
            stopped = plant_snapshot(rack.plants[3])["emitted_steps"]
            self.assertTrue(1 <= stopped <= 8)
            await asyncio.sleep(0.07)
            self.assertEqual(plant_snapshot(rack.plants[3])["emitted_steps"], stopped)
            off = rack.connection.port(3).read()
            self.assertFalse(off.permit or off.phase_known)
            self.assertEqual((off.vm_mv, rack.connection.info().active), (0, 0))

    async def test_lost_terminal_camera_never_replays_completed_physical_train(self):
        asyncio.get_running_loop().set_debug(False)
        async with staged() as (nav, rack, command, _):
            take = nav.carriage
            captures = 0

            async def unplugged(*args):
                nonlocal captures
                captures += 1
                if captures == 2:
                    raise OSError("Terminal carriage camera disconnected")
                return await take(*args)

            with patch.object(nav, "carriage", unplugged):
                first = await command("lost-camera", 0.8)
                emitted = plant_snapshot(rack.plants[3])["emitted_steps"]
                replay = await command("lost-camera", 0.8)
            self.assertGreater(emitted, 0, first)
            self.assertLessEqual(emitted, 8)
            self.assertEqual(first.state, "unknown", first)
            self.assertEqual(first.operation_id, replay.operation_id)
            self.assertEqual(plant_snapshot(rack.plants[3])["emitted_steps"], emitted)
            off = rack.connection.port(3).read()
            self.assertEqual(
                (off.permit, off.vm_mv, rack.connection.info().active), (False, 0, 0)
            )


if __name__ == "__main__":
    unittest.main()
