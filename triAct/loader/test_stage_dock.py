"""Strict public loader interface to the compiled fixture and independent stage-camera endpoint."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
import json
import os
import signal
import sqlite3
from zipfile import ZipFile, ZIP_STORED
from pathlib import Path
import tempfile
import unittest

from bhms.client import Client
from triAct.console.test_field_optics import installed_field
from triAct.console.test_stage_position import navigation_setup
from triAct.firmware.test_gateway_play import LOAD
from .endpoint import DEVICE
from .stage_dock import CLEAR, HELD, FAULT
from .test_contacts import ContactFixture


class StageDockTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.stack = await self.enterAsyncContext(AsyncExitStack())
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        cfg = replace(LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1)
        field, _, _, _, _ = await installed_field(
            self.stack,
            self.root,
            load_slide=False,
            clutch_axes=(3, 4),
            drive_loads={3: cfg, 4: cfg},
            stage_navigation_setup=navigation_setup,
        )
        self.rack = field.rack
        self.contacts = ContactFixture(self.root / "contacts", self.root / "outputs")
        await self.contacts.key()
        self.loader = await self.stack.enter_async_context(
            await Client.connect(
                json.loads((self.root / "ports/ports.json").read_text())[DEVICE],
                strict=True,
            )
        )
        self.pin = json.loads((self.root / "instrument.json").read_text())[
            "loader_dock_sha256"
        ]
        self.lease = (await self.loader.leases_acquire([DEVICE], 20000)).lease.lease_id
        self.stack.push_async_callback(self.loader.leases_release, self.lease)

    async def read(self, prop):
        return (
            await self.loader.properties_read(DEVICE, prop, fresh=True)
        ).observation.value

    async def invoke(self, direction, rev, key, pin=None):
        op = (
            await self.loader.actions_invoke(
                DEVICE,
                "transfer_slide",
                dict(
                    direction=direction,
                    expected_revision=rev,
                    slide_id="ruled-reference",
                    slot=1,
                    dock_sha256=self.pin if pin is None else pin,
                ),
                lease_id=self.lease,
                operation_key=key,
                wait_ms=10,
            )
        ).operation
        while not op.settled:
            op = (await self.loader.operations_wait(op.operation_id, 250)).operation
        return op

    async def test_actual_camera_window_positive_transfer_and_outside_refusal(self):
        observed = await self.read("dock_registration")
        self.assertEqual(
            (observed["qualified"], observed["source"], observed["receipt_sha256"]),
            (True, "fixture", self.pin),
        )
        denied = await self.invoke("load", 0, "wrong-pin", "0" * 64)
        self.assertEqual(denied.state, "failed")
        self.rack.set_clutch(3, "released", hand_pulses=24)
        await asyncio.sleep(0.04)
        self.rack.set_clutch(3, "engaged")
        await asyncio.sleep(0.04)
        rejected = await self.invoke("load", 0, "at-field")
        self.assertEqual(rejected.state, "failed", rejected)
        self.assertIn("capture window", str(rejected.error))
        self.assertEqual(self.rack.dock.read()[:2], (CLEAR, 1))
        self.assertEqual(self.rack.connection.info().active, 0)
        self.assertEqual((await self.read("inventory"))["revision"], 0)
        # Physically bring the free carriage back near the registered capture center.
        self.rack.set_clutch(3, "released", hand_pulses=2)
        await asyncio.sleep(0.04)
        self.rack.set_clutch(3, "engaged")
        await asyncio.sleep(0.04)
        all_samples = []
        for rev, way in enumerate(("load", "return")):
            acq = asyncio.create_task(self.invoke(way, rev, way))
            try:
                await self.contacts.sensors_for_transfer(
                    way == "load", slot=1, start_timeout=15
                )
                done = await acq
            finally:
                if acq.done() and not acq.cancelled():
                    actual = acq.result()
                    self.assertEqual(actual.state, "completed", actual)
                else:
                    acq.cancel()
                    await asyncio.gather(acq, return_exceptions=True)
            self.assertEqual(done.result["dock_sha256"], self.pin)
            self.assertEqual(len(done.result["dock_samples"]), 3)
            self.assertEqual(self.rack.dock.read()[:2], (CLEAR, 1))
            all_samples.extend(done.result["dock_samples"])
        self.assertEqual(len(set(all_samples)), 6)
        for s in all_samples:
            self.assertTrue(any(self.root.rglob(s + ".zip")))
        final = await self.read("inventory")
        self.assertEqual(final["stage"], "")
        self.assertFalse(final["uncertain"])
        self.assertEqual(final["slots"][0], "ruled-reference")
        if directory := os.getenv("TRIACT_DOCK_REVIEW"):
            out = Path(directory)
            out.mkdir(exist_ok=True, parents=True)
            (out / "commission.json").write_bytes(
                next(self.root.rglob(self.pin + ".json")).read_bytes()
            )
            with sqlite3.connect(self.root / "state/loader/custody.sqlite3") as db:
                receipts = [
                    json.loads(x[0])
                    for x in db.execute("SELECT receipt FROM transfers ORDER BY rowid")
                ]
            with ZipFile(
                out / "dock-camera-originals.zip", "w", compression=ZIP_STORED
            ) as z:
                for s in all_samples:
                    z.write(next(self.root.rglob(s + ".zip")), s + ".zip")
            (out / "stage-dock.json").write_text(
                json.dumps(
                    dict(
                        source="fixture",
                        scope="Compiled collector/hub with simulated receiver, two original stage photographs per physical observation",
                        registration=observed,
                        refused_substituted_pin=str(denied.error),
                        refused_off_dock=str(rejected.error),
                        distinct_exposures=2 * len(set(all_samples)),
                        load_return=receipts,
                        final_shelf=final["slots"][0],
                    ),
                    indent=2,
                )
                + "\n"
            )

    async def test_mid_transfer_out_and_back_trips_without_changed_motor_count(self):
        attempt = asyncio.create_task(self.invoke("load", 0, "interrupted"))
        try:
            await self.contacts.wait_action(3, timeout=15)
            self.assertEqual(self.rack.dock.read()[:2], (HELD, 2))
            self.rack.set_clutch(4, "released")
            self.rack.set_clutch(4, "engaged")
            halted = await attempt
        finally:
            if not attempt.done():
                attempt.cancel()
            await asyncio.gather(attempt, return_exceptions=True)
        self.assertNotEqual(halted.state, "completed")
        self.assertEqual(self.rack.dock.read()[0], FAULT)
        self.assertEqual(self.rack.connection.info().active, 0)
        self.assertTrue((await self.read("inventory"))["uncertain"])
        from triAct.firmware.hub.transport import Command, HubError, Outcome

        for port in (3, 4, 9):
            with self.assertRaises(HubError) as denied:
                self.rack.connection.command(Command.TAKE, port)
            self.assertEqual(denied.exception.status, Outcome.INTERLOCK)

        with self.assertRaisesRegex(RuntimeError, "retained"):
            self.rack.connection.port(4).power_on(
                self.rack.connection.info().generation
            )

    async def test_raw_stage_grants_under_lock_and_dead_locator_watchdog(self):
        from triAct.firmware.hub.transport import Command, HubError, Outcome

        rack = self.rack
        # Command the separate fixture latch directly, simulating loss of the host
        # after the request. Direct USB statements bypass the Python axis grant guard.
        rack.dock.request(True)

        def raw_veto(port):
            with self.assertRaises(HubError) as rejected:
                rack.connection.command(Command.TAKE, port)
            self.assertEqual(rejected.exception.status, Outcome.INTERLOCK)

        for port in (3, 4):
            raw_veto(port)
        async with asyncio.timeout(0.6):
            while rack.dock.read()[:2] != (HELD, 2):
                await asyncio.sleep(0.002)
        for port in (3, 4):
            raw_veto(port)
        pid = rack.dock.native_process.pid
        rack.connection.command(Command.TAKE, 9)
        self.assertEqual(os.pread(rack.rails.fileno(), 1, 0), b"\x09")
        os.kill(pid, signal.SIGSTOP)
        try:
            await asyncio.sleep(0.13)
            self.assertEqual(os.pread(rack.rails.fileno(), 1, 0), b"\x00")
            for port in (3, 4, 9):
                raw_veto(port)
            self.assertEqual(rack.connection.info().active, 0)
        finally:
            os.kill(pid, signal.SIGCONT)
        # A dead/disconnected host never causes automatic retraction.
        await asyncio.sleep(0.035)
        self.assertEqual(rack.dock.read()[:2], (HELD, 2))
        rack.dock.request(False)
        for port in (3, 4):
            raw_veto(port)
        async with asyncio.timeout(0.6):
            while rack.dock.read()[:2] != (CLEAR, 1):
                await asyncio.sleep(0.002)

    async def test_dead_locator_removes_live_condenser_supply(self):
        from triAct.firmware.hub.transport import Command, HubError, Outcome
        from .client import HubLoader, Op

        rack = self.rack
        hub = rack.connection
        loader = HubLoader(hub, None)
        self.assertTrue(loader.command(Op.READ).motor_supplies_off)
        self.assertEqual(rack.dock.read()[:2], (CLEAR, 1))
        port = hub.port(9)
        port.power_on(hub.info().generation)
        try:
            port.enable_auxiliary()
            self.assertTrue(loader.command(Op.READ).aux_permit)
            self.assertGreaterEqual(port.read().vm_mv, 9300)
            pid = rack.dock.native_process.pid
            os.kill(pid, signal.SIGSTOP)
            try:
                # The separate hub still runs while the loader output is frozen high.
                await asyncio.sleep(0.13)
                self.assertEqual(os.pread(rack.rails.fileno(), 1, 0), b"\x00")
                self.assertEqual(hub.info().active, 0)
                for axis in (3, 4, 9):
                    with self.assertRaises(HubError) as denied:
                        hub.command(Command.TAKE, axis)
                    self.assertEqual(denied.exception.status, Outcome.INTERLOCK)
            finally:
                os.kill(pid, signal.SIGCONT)
            async with asyncio.timeout(0.6):
                while True:
                    try:
                        recovered = loader.command(Op.READ)
                    except HubError as exc:
                        if exc.status != Outcome.NO_REPLY:
                            raise
                    else:
                        if recovered.motor_supplies_off:
                            break
                    await asyncio.sleep(0.005)
            self.assertLess(port.read().vm_mv, 1000)
            self.assertFalse(loader.command(Op.READ).aux_permit)
        finally:
            port.withdraw()

    async def test_jammed_actuator_never_supplies_receiver_or_transfer(self):
        # The command bits still request entry; the independent model physically
        # stops the screw partway, leaving *both* end witnesses low.
        os.pwrite(self.rack.dock.stream.fileno(), b"\x02", 1)
        res = await self.invoke("load", 0, "jam")
        self.assertNotEqual(res.state, "completed")
        self.assertEqual(self.rack.dock.read()[:2], (FAULT, 0))
        self.assertEqual(self.rack.connection.info().active, 0)
        self.assertEqual((await self.read("inventory"))["revision"], 0)


class PhysicalScope(unittest.TestCase):
    def test_existing_hardware_cannot_adopt_a_fixture_receipt(self):
        from types import SimpleNamespace
        from .stage_dock import Guard, qualify

        nav = SimpleNamespace(source="hardware", lock=asyncio.Lock())
        guard = Guard(nav)
        self.assertEqual(guard.registration()["qualified"], False)
        self.assertEqual(guard.registration()["source"], "hardware")
        with self.assertRaisesRegex(ValueError, "unqualified"):
            guard.require()
        with self.assertRaisesRegex(ValueError, "physical|Physical"):
            qualify(nav, {"source": "hardware"}, "0" * 64)
