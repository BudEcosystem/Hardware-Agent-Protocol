"""Installed API over BHMS and native USB/loader devices; contact signals are test inputs."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import json
import tempfile
import unittest
from pathlib import Path

from bhms.client import Client

from triAct.firmware.hub.fixture import native_fixture
from triAct.loader.client import HubLoader, Op
from triAct.loader.test_contacts import ContactFixture
from triAct.loader.endpoint import DEVICE, LoaderCommission, device_server


class Installed(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sensor = self.root / "contacts"
        self.output = self.root / "drive"
        self.contacts = ContactFixture(self.sensor, self.output)
        self.rack = self.enterContext(
            native_fixture(loader_sensors=self.sensor, loader_actuators=self.output)
        )
        self.hub = self.rack.connection
        self.wire = HubLoader(self.hub, None)
        boot = self.wire.command(Op.READ).boot
        self.profile = LoaderCommission(
            "set A",
            "operator-session-7",
            f"{boot:016x}",
            ("slide A", "slide B", "", "", "", ""),
        )
        self.active = False
        self.addAsyncCleanup(self.disconnect)
        await self.connect()

    async def connect(self):
        self.server, self.loader = device_server(
            self.hub, self.profile, self.root / "state", simulated=True
        )
        uri = "unix:" + str(self.root / "loader.sock")
        self.listener = await self.server.listen(uri)
        self.client = await Client.connect(uri)
        self.active = True
        self.lease = (await self.client.leases_acquire([DEVICE], 12000)).lease.lease_id

    async def disconnect(self):
        if self.active:
            await self.client.close()
            await self.listener.close()
            await self.server.close()
            self.loader.close()
            self.active = False

    async def inventory(self):
        reading = (
            await self.client.properties_read(DEVICE, "inventory", fresh=True)
        ).observation
        self.assertEqual(reading.quality, "valid")
        return reading.value

    async def invoke(self, direction, rev, key, wait=0, slide_id="slide B", slot=2):
        return await self.client.actions_invoke(
            DEVICE,
            "transfer_slide",
            dict(
                direction=direction, slide_id=slide_id, slot=slot, expected_revision=rev
            ),
            lease_id=self.lease,
            operation_key=key,
            wait_ms=wait,
        )

    async def finish(self, op):
        for _ in range(180):
            op = (await self.client.operations_get(op.operation_id)).operation
            if op.state in ("completed", "canceled", "failed", "unknown"):
                return op
            await asyncio.sleep(0.015)
        self.fail(f"Operation did not settle: {op}")

    async def test_registration_preserves_old_journals_and_requires_matching_hardware(self):
        previous_fields = {
            key: getattr(self.profile, key)
            for key in ("cassette_id", "registration_id", "controller_boot", "slots", "stage")
        }
        expected = sha256(json.dumps(previous_fields, sort_keys=True).encode()).hexdigest()
        stored = self.loader.db.execute("SELECT profile FROM custody WHERE singleton=1").fetchone()
        self.assertEqual(stored, (expected,))
        changed = replace(self.profile, pickup_revision=1)
        for simulated, message in ((False, "physical qualification"), (True, "pickup mechanism")):
            directory = self.root / ("different-mechanism-" + str(simulated))
            with self.assertRaisesRegex(ValueError, message):
                device_server(self.hub, changed, directory, simulated=simulated)
        self.assertTrue(self.wire.command(Op.READ).motor_supplies_off)
        self.assertEqual((await self.inventory())["revision"], 0)

    async def test_registered_roundtrip_replay_and_unobserved_shelves(self):
        seen = await self.inventory()
        self.assertEqual(seen["registered_slots"], list(self.profile.slots))
        self.assertEqual(seen["sensor_evidence"], "simulated")
        self.assertFalse(seen["uncertain"])
        denied = await self.invoke("load", 0, "no-key", 500)
        self.assertEqual(denied.operation.state, "failed")
        self.assertEqual(self.hub.info().active, 0)
        self.assertEqual((await self.inventory())["revision"], 0)
        await self.contacts.key()
        for loading, revision in [(True, 0), (False, 1)]:
            verb = "load" if loading else "return"
            self.assertEqual(
                (
                    await self.invoke(verb, revision, "wrong-" + verb, 500, "slide A")
                ).operation.state,
                "failed",
            )
            call = await self.invoke(verb, revision, verb)
            await self.contacts.sensors_for_transfer(loading)
            op = await self.finish(call.operation)
            self.assertEqual(op.state, "completed", op)
            self.assertTrue(op.result["rail_off"] and op.result["reported_landed"])
            self.assertEqual(op.result["revision"], revision + 1)
            result = await self.inventory()
            self.assertEqual(result["stage"], "slide B" if loading else "")
            self.assertEqual(result["slots"][0], "slide A")
            self.assertEqual(self.hub.info().active, 0)
        receipt = json.loads(
            self.loader.db.execute(
                "SELECT receipt FROM transfers WHERE op=?", (op.operation_id,)
            ).fetchone()[0]
        )
        self.assertGreaterEqual(len(receipt["phase_observations"]), 10)
        await self.disconnect()
        await self.connect()
        duplicate = await self.invoke("return", 1, "return", 500)
        self.assertTrue(duplicate.replayed)
        self.assertEqual(duplicate.operation.operation_id, op.operation_id)
        self.assertEqual((await self.inventory())["revision"], 2)

    async def test_stop_persists_uncertainty_and_drop_after_restart(self):
        await self.contacts.key()
        call = await self.invoke("load", 0, "stop")
        await self.contacts.wait_action(4)
        await self.client.stop("operator stop", device_ids=[DEVICE])
        result = await self.finish(call.operation)
        self.assertNotEqual(result.state, "completed")
        self.assertEqual(self.hub.info().active, 0)
        self.assertFalse(self.wire.command(Op.READ).action)
        await self.disconnect()
        await self.connect()
        state = await self.inventory()
        self.assertTrue(state["uncertain"])
        await self.contacts.key()
        denied = await self.invoke("load", state["revision"], "no-recovery", 500)
        self.assertEqual(denied.operation.state, "failed")
        self.assertFalse(self.loader.db.execute("SELECT * FROM transfers").fetchone())

    async def test_busy_other_port_and_changed_stage_witness(self):
        other = self.hub.port(1)
        other.power_on(self.hub.info().generation)
        try:
            denied = await self.invoke("load", 0, "busy", 500)
            self.assertEqual(denied.operation.state, "failed")
            self.assertEqual(self.hub.info().active, 1)
        finally:
            other.withdraw()
        self.contacts.switch(off="stage_empty", on="stage_glass")
        state = await self.inventory()
        self.assertTrue(state["uncertain"])
        self.assertEqual(state["stage"], "")
        self.assertIn("selected shelf", state["reason"])

    async def test_removed_then_reseated_cassette_invalidates_journal_between_reads(
        self,
    ):
        await self.contacts.key()
        self.contacts.switch(off="rack")
        await asyncio.sleep(0.020)
        self.contacts.switch(on="rack")
        await self.contacts.key()
        # Each raw sensor now agrees and the key has physically been pressed again.
        # The controller's sticky discontinuity counter still fences the old ID map.
        op = await self.invoke("load", 0, "old-registration", 500)
        self.assertEqual(op.operation.state, "failed")
        state = await self.inventory()
        self.assertTrue(state["uncertain"])
        self.assertGreater(state["custody_epoch"], 0)
        self.assertEqual(self.hub.info().active, 0)

    async def test_sdk_cancel_reserves_unknown_without_reissuing(self):
        await self.contacts.key()
        call = await self.invoke("load", 0, "cancel-key")
        await self.contacts.wait_action(4)
        await self.client.operations_cancel(
            call.operation.operation_id, reason="fixture index stalled"
        )
        op = await self.finish(call.operation)
        self.assertEqual(op.state, "canceled", op)
        observed = await self.inventory()
        self.assertTrue(observed["uncertain"])
        self.assertFalse(self.wire.command(Op.READ).owner)
        self.assertEqual(self.hub.info().active, 0)
        replay = await self.invoke("load", 0, "cancel-key", 500)
        self.assertTrue(replay.replayed)
        self.assertEqual(replay.operation.operation_id, op.operation_id)

    async def test_hub_serve_publishes_shared_manifest(self):
        from triAct.firmware.hub.__main__ import serve

        await self.disconnect()
        state_dir = self.root / "rack-state"
        sockets = self.root / "ports"
        task = asyncio.create_task(
            serve(self.hub, [], state_dir, sockets, True, self.profile)
        )
        try:
            for _ in range(60):
                if (sockets / "ports.json").exists() or task.done():
                    break
                await asyncio.sleep(0.01)
            self.assertFalse(task.done())
            manifest = json.loads((sockets / "ports.json").read_text())
            self.assertEqual(set(manifest), {DEVICE})
            client = await Client.connect(manifest[DEVICE])
            try:
                reading = await client.properties_read(DEVICE, "inventory", fresh=True)
                self.assertEqual(
                    reading.observation.value["controller_boot"],
                    self.profile.controller_boot,
                )
            finally:
                await client.close()
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse((sockets / "ports.json").exists())
