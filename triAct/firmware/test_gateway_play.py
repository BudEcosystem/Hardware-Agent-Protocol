"""Exercise characterized backlash through BHMS, switched rails and the native pod."""

import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest

from bhms.client import Client

from .gateway import Commission, device_server
from .hub.fixture import native_fixture
from .hub.load_fixture import DriveLoad, plant_snapshot
from .link import Mode, Op, Request, Refused

NAME = "triact-ax05"
LOAD = DriveLoad(
    "Native commissioning example, centered 13-pulse upstream and 6-pulse downstream play",
    2,
    1.7,
    1.8,
    0.84,
    3.05,
    0.86,
    4.5,
    0.2,
    0.25,
    19,
    ((0, 0.7, 0.7),),
    13,
)


@asynccontextmanager
async def installed(load=LOAD, width=13, initial=6):
    async with AsyncExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="tcplay-")))
        fixture = stack.enter_context(native_fixture(drive_loads={5: load}))
        port = fixture.connection.port(5)
        initial_read = port.read()
        profile = Commission(
            "AX05",
            initial_read.uid,
            initial_read.boot,
            initial_read.owner,
            initial_read.encoder,
            initial_read.invalid_edges,
            0,
            -1000,
            1000,
            1,
            load.period_ms,
            700,
            upstream_backlash_pulses=width,
            initial_flank_pulses=initial,
        )
        server, _ = device_server(
            port, profile, tmp / "store", simulated=True, switched_supply=True
        )
        stack.push_async_callback(server.close)
        uri = "unix:" + str(tmp / "gateway.sock")
        listener = await server.listen(uri)
        stack.push_async_callback(listener.close)
        client = await stack.enter_async_context(await Client.connect(uri, strict=True))
        lease = (await client.leases_acquire([NAME], 30000)).lease.lease_id

        async def move(pulses, key, wait=5000):
            action = "trim_relative" if abs(pulses) <= 4 else "move_relative"
            return await client.actions_invoke(
                NAME,
                action,
                {"pulses": pulses},
                operation_key=key,
                lease_id=lease,
                wait_ms=wait,
            )

        async def state():
            return (
                await client.properties_read(NAME, "commissioned_state", fresh=True)
            ).observation.value

        yield fixture, port, move, state


async def reversal_bench():
    result = {
        "evidence": "Simulated mechanics, native C pod and carrier, switched motor rail and BHMS.",
        "axis": "AX05",
        "width": 13,
        "initial_flank": 6,
        "downstream_width": 6,
        "moves": [],
    }
    # Repeated rail releases include negative/positive flanks, dead travel, a
    # partly consumed reversal, multi-bin travel and a return through the datum.
    deltas = (324, -648, 1, 4, 5, 3, 16, 295, -324, 324)
    # Reference points independently computed by projecting the old spindle into
    # the contact limits of the new rotor. No gateway model function is used.
    motor = spindle = knob = 0
    async with installed() as (fixture, port, move, state):
        for index, d in enumerate(deltas):
            before = await state()
            reply = await move(d, f"bounded-{index}")
            op = reply.operation
            assert op.state == "completed", op
            motor += d
            spindle = min(motor + 6, max(motor - 7, spindle))
            knob = min(spindle + 3, max(spindle - 3, knob))
            observed = await state()
            plant = plant_snapshot(fixture.plants[5])
            assert (
                plant["rotor_pulses"],
                plant["spindle_pulses"],
                plant["knob_pulses"],
            ) == (motor, spindle, knob)
            expected = {
                "absolute_pulses": motor,
                "encoder_edges": round(spindle * 17 / 75),
                "upstream_backlash_pulses": 13,
                "play_flank_pulses": motor - spindle + 6,
                "spindle_model_pulses": spindle,
                "encoder_sign": 1,
                "datum_pulses": 0,
                "datum_encoder_edges": 0,
                "initial_flank_pulses": 6,
                "motor_permit": False,
            }
            assert all(op.result[k] == observed[k] == v for k, v in expected.items()), (
                op,
                observed,
                expected,
            )
            assert (
                op.result["delta_edges"]
                == observed["encoder_edges"] - before["encoder_edges"]
            )
            assert (
                op.result["vm_off_mv"] == observed["vm_mv"] == 0
                and observed["reference_valid"]
            )
            assert (
                port.read().mode == Mode.IDLE and fixture.connection.info().active == 0
            )
            assert (
                plant["engagements"] == index + 1
                and plant["phase_alignment_steps"] == 0
            )
            result["moves"].append(
                {
                    "command": d,
                    **expected,
                    "independent_knob_pulses": knob,
                    "rail_off_mv": observed["vm_mv"],
                }
            )
            if index == 1:
                replay = await move(d, f"bounded-{index}")
                assert (
                    replay.replayed and replay.operation.operation_id == op.operation_id
                )
                assert plant_snapshot(fixture.plants[5]) == plant
        result["final_plant"] = plant_snapshot(fixture.plants[5])
    return result


class PlayGateway(unittest.IsolatedAsyncioTestCase):
    def test_positive_width_requires_an_explicit_commissioned_flank(self):
        values = (
            "AX05",
            "0123456789abcdef13579bd5",
            1,
            0,
            0,
            0,
            0,
            -100,
            100,
            1,
            2,
            100,
        )
        self.assertEqual(Commission(*values).initial_flank_pulses, 0)
        for width, flank in (
            (13, None),
            (13, 14),
            (13, -1),
            (0, 1),
            (65, 0),
            (3, False),
        ):
            with self.subTest(width=width, flank=flank), self.assertRaises(ValueError):
                Commission(
                    *values, upstream_backlash_pulses=width, initial_flank_pulses=flank
                )

    async def test_reversals_info_replay_and_zero_edge_dead_travel(self):
        report = await reversal_bench()
        self.assertEqual(report["moves"][0]["spindle_model_pulses"], 317)
        self.assertEqual(report["moves"][0]["independent_knob_pulses"], 314)
        # Four consecutive moves consume 13 pulses of slack without an encoder tick.
        self.assertEqual(len({r["encoder_edges"] for r in report["moves"][1:6]}), 1)

    async def test_sustained_stall_trips_after_calibrated_takeup(self):
        load = replace(LOAD, forward_breakaway_extra_mNm=100)
        async with installed(load) as (fixture, port, move, state):
            failed = (await move(324, "stall")).operation
            self.assertEqual(failed.state, "failed")
            stopped = port.read()
            self.assertEqual(
                (stopped.fault, stopped.permit, stopped.vm_mv), (5, False, 0)
            )
            plant = plant_snapshot(fixture.plants[5])
            self.assertEqual(
                plant["rotor_pulses"], 10
            )  # seven upstream pulses plus three at cup
            self.assertEqual((plant["spindle_pulses"], plant["knob_pulses"]), (3, 0))
            self.assertLess(plant["emitted_steps"], 30)
            self.assertFalse((await state())["reference_valid"])
            self.assertEqual((await move(-20, "recover")).operation.state, "failed")
            self.assertEqual(plant_snapshot(fixture.plants[5]), plant)

    async def test_missing_firmware_model_readback_prevents_even_the_first_step(self):
        async with installed() as (fixture, port, move, state):
            exchange = port.exchange

            def missing_model(request):
                reply = exchange(request)
                if request.op == Op.READ and request.a == 81:
                    return replace(reply, play_width=None)
                return reply

            port.exchange = missing_model
            failure = (await move(324, "bad-firmware-model")).operation
            self.assertEqual(failure.state, "failed")
            self.assertIn("model", failure.error.message)
            self.assertEqual(plant_snapshot(fixture.plants[5])["emitted_steps"], 0)
            self.assertFalse((await state())["reference_valid"])
            self.assertEqual(port.read().vm_mv, 0)

    async def test_encoder_drift_after_motor_vm_release_invalidates_receipt(self):
        async with installed() as (fixture, port, move, state):
            drop = port.power_off

            def drop_and_unload():
                off = drop()
                read = port.read

                # A one-edge shaft relaxation after VM has reached zero.
                def unloaded():
                    received = read()
                    return replace(received, encoder=received.encoder + 1)

                port.read = unloaded
                return off

            port.power_off = drop_and_unload
            failure = (await move(32, "relaxation")).operation
            self.assertEqual(failure.state, "failed")
            self.assertEqual(fixture.connection.info().active, 0)
            self.assertFalse((await state())["reference_valid"])
            self.assertEqual(plant_snapshot(fixture.plants[5])["emitted_steps"], 32)

    async def test_unmodeled_spindle_motion_refused_and_power_removed(self):
        load = replace(LOAD, backlash_pulses=0, upstream_backlash_pulses=0)
        async with installed(load) as (fixture, port, move, state):
            failed = (await move(40, "mismatch")).operation
            self.assertEqual(failed.state, "failed")
            self.assertIn("spindle", failed.error.message.lower())
            self.assertEqual(port.read().vm_mv, 0)
            self.assertFalse((await state())["reference_valid"])
            self.assertEqual(plant_snapshot(fixture.plants[5])["spindle_pulses"], 40)

    async def test_rail_loss_during_takeup_cuts_drive(self):
        async with installed() as (fixture, port, move, state):
            await move(400, "rail-drop", 0)
            async with asyncio.timeout(2):
                while not plant_snapshot(fixture.plants[5])["emitted_steps"]:
                    await asyncio.sleep(0.001)
            os.pwrite(fixture.contacts.fileno(), b"\x7e", 0)
            # Wait for the accepted BHMS operation to relinquish its original
            # hub generation before requesting a separate downstream observation.
            replay = await move(400, "rail-drop")
            self.assertTrue(replay.replayed)
            self.assertIn(replay.operation.state, ("failed", "unknown"))
            observed = await state()
            self.assertFalse(observed["reference_valid"])
            self.assertEqual(observed["vm_mv"], 0)
            self.assertLess(plant_snapshot(fixture.plants[5])["emitted_steps"], 400)
            self.assertFalse(port.read().permit)

    async def test_retained_flank_cannot_be_changed_by_a_new_claim(self):
        async with installed() as (fixture, port, move, state):
            self.assertEqual((await move(24, "prime")).operation.state, "completed")
            baseline = port.read()
            profile = Commission(
                "AX05",
                baseline.uid,
                baseline.boot,
                baseline.owner,
                baseline.encoder,
                baseline.invalid_edges,
                24,
                -1000,
                1000,
                1,
                2,
                700,
                baseline.phase_index,
                upstream_backlash_pulses=13,
                initial_flank_pulses=13,
            )
            port.start_supply(profile, baseline.owner, baseline.encoder)
            try:
                claim = port.exchange(
                    Request(Op.CLAIM, baseline.boot, baseline.owner, 123, 1000)
                )
                for flank, width in ((0, 13), (13, 14), (0, 0)):
                    code = 1 + baseline.phase_index + 32 * (flank + 65 * width)
                    with self.assertRaises(Refused) as refused:
                        port.exchange(
                            Request(
                                Op.PHASE_REFERENCE,
                                claim.boot,
                                claim.owner,
                                1,
                                -100,
                                100,
                                code,
                            )
                        )
                    self.assertEqual(
                        refused.exception.reply.status.name, "NO_REFERENCE"
                    )
                self.assertFalse(port.read().permit)
                self.assertEqual(plant_snapshot(fixture.plants[5])["emitted_steps"], 24)
            finally:
                port.stop()
                port.power_off()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args, rest = parser.parse_known_args()
    if args.report:
        args.report.write_text(
            json.dumps(asyncio.run(reversal_bench()), indent=2) + "\n"
        )
    else:
        unittest.main(argv=[__file__, *rest])
