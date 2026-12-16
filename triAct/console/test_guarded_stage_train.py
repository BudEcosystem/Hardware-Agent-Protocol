"""Verify the finite train bound on the compiled two-clutch stage via public MCP."""

import asyncio
import json
import unittest

from .gauge_experiment import call
from .test_frame_interlock import ClientSession, plant_snapshot, station


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class GuardedStageTrain(unittest.IsolatedAsyncioTestCase):
    async def test_signed_composite_and_replay(self):
        asyncio.get_running_loop().set_debug(False)
        async with station() as (field, run, agent, command):
            requested = dict(axis="AX04", pulses=-19, from_frame_key="stationary")
            result = (await command("drive_pod", "segmented", **requested))["operation"]
            self.assertEqual(result["frame_guard"]["max_pulses_per_train"], 8)
            self.assertEqual(result["arguments"]["pulses"], -19)
            self.assertEqual(
                [s["arguments"]["pulses"] for s in result["segments"]], [-8, -8, -3]
            )
            self.assertEqual(len(set(result["child_operation_ids"])), 3)
            self.assertTrue(
                all(
                    not s["result"]["motor_permit"] and s["result"]["vm_off_mv"] == 0
                    for s in result["segments"]
                )
            )
            self.assertEqual(result["result"]["absolute_pulses"], -19)
            self.assertEqual(tuple(field.positions()), (0, -19))
            other = await command("drive_pod", "segmented", **requested)
            self.assertEqual(other["operation"], result)
            self.assertEqual(tuple(field.positions()), (0, -19))
            self.assertEqual(
                (await call(agent, "recover_command", run_id=run, key="segmented"))[
                    "command"
                ]["state"],
                "completed",
            )

    async def test_orthogonal_handback_during_train(self):
        asyncio.get_running_loop().set_debug(False)
        async with station() as (field, run, agent, command):
            rack = field.rack

            def count():
                return plant_snapshot(rack.plants[3])["emitted_steps"]

            move = asyncio.create_task(
                command(
                    "drive_pod",
                    "interrupted",
                    axis="AX03",
                    pulses=70,
                    from_frame_key="stationary",
                )
            )
            try:
                async with asyncio.timeout(8):
                    while count() < 2:
                        if move.done():
                            self.fail(str(await move))
                        await asyncio.sleep(0.001)
                before = count()
                rack.set_clutch(4, "released")
                await asyncio.sleep(0.025)
                rack.set_clutch(4, "engaged")
                with self.assertRaises(RuntimeError):
                    await move
            finally:
                move.cancel()
                await asyncio.gather(move, return_exceptions=True)
            stopped = count()
            self.assertLessEqual(stopped - before, 8)
            self.assertLess(stopped, 70)
            self.assertEqual(rack.connection.info().active, 0)
            self.assertEqual(rack.connection.port(3).read().vm_mv, 0)
            await asyncio.sleep(0.04)
            self.assertEqual(count(), stopped)
            outcome = (
                await call(agent, "recover_command", run_id=run, key="interrupted")
            )["command"]["state"]
            self.assertEqual(outcome, "outcome_unknown")
            print(
                "Released train witness",
                json.dumps(
                    dict(
                        requested=70,
                        at_release=before,
                        stopped=stopped,
                        later_steps=stopped - before,
                        outcome=outcome,
                    )
                ),
            )
