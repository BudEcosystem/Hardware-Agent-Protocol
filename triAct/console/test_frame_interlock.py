"""Public frame-bound XY actions on a nine-pod native rack with two guarded stage axes."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

from .gauge_experiment import call
from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from .test_stage_recovery import MarkedSlide, PROFILE
from triAct.firmware.hub.load_fixture import plant_snapshot
from triAct.firmware.link import Op, Request


@asynccontextmanager
async def station():
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        field, _, _, run, origin = await installed_field(
            stack,
            root,
            optical_plant=MarkedSlide,
            clutch_axes=(3, 4),
            instrument_options={"stage_landmark": PROFILE},
        )
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "triAct.console.agent_stdio", "--url", origin],
        )
        pipes = await stack.enter_async_context(
            stdio_client(params, errlog=stack.enter_context(open(os.devnull, "w")))
        )
        agent = await stack.enter_async_context(ClientSession(*pipes))
        await agent.initialize()

        async def command(name, key, **arguments):
            return await call(
                agent,
                name,
                run_id=run,
                key=key,
                reason="Check the fitted stage against its registered camera frame.",
                **arguments,
            )

        await command("capture_stage_reference", "stationary")
        yield field, run, agent, command


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class FrameInterlock(unittest.IsolatedAsyncioTestCase):
    async def test_success_with_fresh_cross_axis_witness(self):
        asyncio.get_running_loop().set_debug(False)
        async with station() as (field, run, agent, command):
            before = field.positions()
            await command(
                "drive_pod",
                "clean",
                axis="AX03",
                pulses=20,
                from_frame_key="stationary",
            )
            history = (await call(agent, "recover_command", run_id=run, key="clean"))[
                "command"
            ]
            self.assertEqual(history["state"], "completed")
            self.assertEqual(tuple(field.positions()), (before[0] + 20, before[1]))
            self.assertFalse(field.rack.connection.port(3).read().permit)
            self.assertEqual(field.rack.connection.info().active, 0)

    async def test_other_stage_clutch_excursion_with_unchanged_encoder(self):
        asyncio.get_running_loop().set_debug(False)
        async with station() as (field, run, agent, command):
            rack = field.rack

            def emitted():
                return plant_snapshot(rack.plants[3])["emitted_steps"]

            def y_fork():
                return rack.connection.port(4).exchange(Request(Op.READ, a=82))

            prior_y = y_fork()
            self.assertEqual(prior_y.clutch_state, "engaged")
            before = emitted()
            drive = asyncio.create_task(
                command(
                    "drive_pod",
                    "orthogonal-handback",
                    axis="AX03",
                    pulses=70,
                    from_frame_key="stationary",
                )
            )
            try:
                async with asyncio.timeout(6):
                    while emitted() < before + 5:
                        if drive.done():
                            self.fail(
                                f"No powered X motion before Y takeover: {await drive}"
                            )
                        await asyncio.sleep(0.001)
                epoch_at_release = time.monotonic()
                counter_at_release = emitted()
                rack.set_clutch(4, "released")
                async with asyncio.timeout(2):
                    while y_fork().clutch_state != "released":
                        await asyncio.sleep(0.001)
                rack.set_clutch(4, "engaged")
                last_edge_time = epoch_at_release
                current = counter_at_release
                async with asyncio.timeout(8):
                    while not drive.done():
                        latest = emitted()
                        if latest != current:
                            current = latest
                            last_edge_time = time.monotonic()
                        await asyncio.sleep(0.001)
                with self.assertRaises(RuntimeError):
                    await drive
            finally:
                drive.cancel()
                await asyncio.gather(drive, return_exceptions=True)
            final_counter = emitted()
            self.assertLess(final_counter - before, 70)
            self.assertGreaterEqual(final_counter, counter_at_release)
            await asyncio.sleep(0.04)
            self.assertEqual(emitted(), final_counter)
            final_y = y_fork()
            self.assertEqual(final_y.encoder, prior_y.encoder)
            self.assertEqual(final_y.clutch_state, "engaged")
            self.assertGreater(final_y.clutch_epoch, prior_y.clutch_epoch)
            x = rack.connection.port(3).read()
            self.assertFalse(x.permit)
            self.assertEqual(x.vm_mv, 0)
            self.assertEqual(rack.connection.info().active, 0)
            history = (
                await call(
                    agent, "recover_command", run_id=run, key="orthogonal-handback"
                )
            )["command"]
            self.assertEqual(history["state"], "outcome_unknown")
            print(
                "Frame interlock native observation",
                json.dumps(
                    {
                        "partial_steps": final_counter - before,
                        "post_takeover_steps": final_counter - counter_at_release,
                        "last_observed_X_edge_after_Y_release_ms": round(
                            (last_edge_time - epoch_at_release) * 1000, 2
                        ),
                        "Y_encoder": final_y.encoder,
                        "Y_epoch": [prior_y.clutch_epoch, final_y.clutch_epoch],
                        "journal": history["state"],
                        "X_vm_mV": x.vm_mv,
                    },
                    sort_keys=True,
                ),
            )


if __name__ == "__main__":
    unittest.main()
