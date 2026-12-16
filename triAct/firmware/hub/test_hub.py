"""Exercise the compiled hub, physical-port fences, nine pod cores, and EXT loader hop."""

from binascii import crc_hqx
import asyncio
from dataclasses import replace
import os
from pathlib import Path
import select
import struct
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ..link import Mode, Op, Request
from .fixture import _wait_for_boot, native_fixture
from .transport import Command, HubError, Outcome


class FixtureBoot(unittest.TestCase):
    def test_passive_recovery_and_optional_devices(self):
        with native_fixture(ax09_logic="ext-motion", wait_for_boot=False) as f:
            raw = f.connection.command
            observed = []
            loader_probe = (Command.FORWARD, 9, b"TL\x01\x01")

            def observed_command(op, port, payload, **kw):
                observed.append((op, port, payload[:4]))
                if len(observed) == 1:
                    raise HubError(Outcome.NO_REPLY, f.connection.state)
                reply = raw(op, port, payload, **kw)
                if observed[-1] == loader_probe and observed.count(loader_probe) == 1:
                    f.connection.state = replace(
                        f.connection.state, loader_stop_pending=True
                    )
                return reply

            with patch.object(f.connection, "command", side_effect=observed_command):
                _wait_for_boot(f.connection, use_loader=False)
                _wait_for_boot(f.connection, use_loader=True)
            reads = [(Command.FORWARD, n, b"TP\x01\x01") for n in range(1, 9)]
            self.assertEqual(
                observed,
                reads[:1] + reads + reads + [loader_probe, loader_probe],
            )
            self.assertEqual(f.connection.state.active, 0)

    def test_stale_boot_read_propagates_and_an_absent_device_has_a_deadline(self):
        with native_fixture(wait_for_boot=False) as f:
            with patch.object(
                f.connection,
                "command",
                side_effect=HubError(Outcome.STALE, f.connection.state),
            ) as cmd:
                with self.assertRaises(HubError) as exc:
                    _wait_for_boot(f.connection, False)
                self.assertEqual(exc.exception.status, Outcome.STALE)
                self.assertEqual(cmd.call_count, 1)
            with (
                patch.object(f.connection, "command", side_effect=TimeoutError) as cmd,
                patch("triAct.firmware.hub.fixture.time") as clock,
            ):
                clock.monotonic.side_effect = [0, 0, 2.1]
                with self.assertRaisesRegex(TimeoutError, "AX01"):
                    _wait_for_boot(f.connection, False)
                self.assertEqual(cmd.call_count, 1)


class HubTest(unittest.TestCase):
    def setUp(self):
        fixture = native_fixture()
        self.f = fixture.__enter__()
        self.addCleanup(fixture.__exit__, None, None, None)
        self.h = self.f.connection

    def contacts(self, bits):
        os.pwrite(self.f.contacts.fileno(), bytes([bits]), 0)
        for _ in range(100):
            if self.h.info().inputs == bits:
                return
            time.sleep(0.002)
        self.fail("Native contact sample did not change")

    def wait_active(self, number):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if self.h.info().active == number and os.pread(
                self.f.rails.fileno(), 1, 0
            ) == bytes([number]):
                return
            time.sleep(0.002)
        self.fail("Physical request and readback did not converge")

    def test_distinct_ports_and_downstream_voltage(self):
        self.assertEqual(self.h.info().active, 0)
        ids = []
        for n in range(1, 10):
            p = self.h.port(n)
            before = p.read()
            ids.append(before.uid)
            self.assertEqual((before.vm_mv, before.mode), (0, Mode.IDLE))
            profile = SimpleNamespace(
                axis=f"AX{n:02d}", boot=before.boot, uid=before.uid, invalid_edges=0
            )
            p.start_supply(profile, 0, 0)
            self.wait_active(n)
            self.assertEqual(p.read().vm_mv, 12000)
            self.assertEqual(self.h.port(1 if n != 1 else 2).read().vm_mv, 0)
            with self.assertRaises(HubError) as busy:
                self.h.command(Command.TAKE, 1 if n != 1 else 2)
            self.assertEqual(busy.exception.status, Outcome.BUSY)
            self.assertEqual(p.power_off(), 0)
        self.assertEqual(len(set(ids)), 9)

    def test_independent_focus_trip_and_global_inhibit(self):
        self.h.command(Command.TAKE, 1)
        gen = self.h.state.generation
        self.contacts(0x7F & ~0x12)  # physical ceiling comparator plus focus latch
        self.wait_active(0)
        self.assertNotEqual(self.h.state.generation, gen)
        with self.assertRaises(HubError) as e:
            self.h.command(Command.TAKE, 2)
        self.assertEqual(e.exception.status, Outcome.INTERLOCK)
        self.h.command(Command.TAKE, 3)
        self.wait_active(3)
        self.contacts(0x7F)
        self.wait_active(3)
        self.contacts(0x7F & ~0x05)
        self.wait_active(0)
        self.contacts(0x7F)
        self.wait_active(0)
        with self.assertRaises(HubError) as stale:
            self.h.command(Command.TAKE, 1, expected_generation=gen)
        self.assertEqual(stale.exception.status, Outcome.STALE)

    def test_reads_do_not_extend_rail_lease_or_replay_old_grant(self):
        start = self.h.info()
        q = struct.pack(
            "<2sBBB3xQI32s",
            b"TH",
            1,
            Command.TAKE,
            4,
            start.generation,
            start.sequence + 1,
            bytes(32),
        )
        original = q + struct.pack("<H", crc_hqx(q, 0xFFFF))
        self.h.command(Command.TAKE, 4)
        p = self.h.port(4)
        end = time.monotonic() + 1.1
        while time.monotonic() < end:
            self.h.info()
            try:
                p.read()
            except HubError as exc:
                self.assertEqual(exc.status, Outcome.STALE)
            time.sleep(0.015)
        self.wait_active(0)
        raw = self.h.serial.frame(original, b"TS\x01", 102, lambda frame: bytes(frame))
        self.assertEqual(raw[5], Outcome.STALE)
        self.wait_active(0)

    def test_bad_usb_crc_and_unpowered_mutation(self):
        info = self.h.info()
        body = struct.pack(
            "<2sBBB3xQI32s",
            b"TH",
            1,
            Command.TAKE,
            5,
            info.generation,
            info.sequence + 1,
            bytes(32),
        )
        damaged = body + struct.pack("<H", crc_hqx(body, 0xFFFF) ^ 1)
        os.write(self.h.serial.fd, damaged[:19] + damaged)
        self.assertFalse(select.select([self.h.serial.fd], [], [], 0.03)[0])
        self.wait_active(0)
        with self.assertRaises(HubError) as e:
            self.h.command(Command.FORWARD, 5, Request(Op.CLAIM, 1, 0, 7, 500).encode())
        self.assertEqual(e.exception.status, Outcome.RAIL_OFF)
        self.assertEqual(self.h.port(5).read().owner, 0)

    def test_input_change_while_idle_invalidates_buffered_grant(self):
        gen = self.h.info().generation
        self.contacts(0x7E)
        self.contacts(0x7F)
        with self.assertRaises(HubError) as e:
            self.h.command(Command.TAKE, 6, expected_generation=gen)
        self.assertEqual(e.exception.status, Outcome.STALE)
        self.wait_active(0)

    def test_loader_status_traverses_only_ext_and_local_motion_is_gated(self):
        def local(op, seq):
            body = struct.pack("<2sBBQIIIIH", b"TL", 1, op, 0, 0, seq, 0, 0, 0)
            return body + struct.pack("<H", crc_hqx(body, 0xFFFF))

        query = local(1, 0x342099AA)
        _, reply = self.h.command(Command.FORWARD, 9, query)
        self.assertEqual(reply[:4], b"TS\x01\x01")
        self.assertEqual(struct.unpack_from("<I", reply, 36)[0], 0x342099AA)
        self.assertEqual(reply[60:62], query[30:32])
        self.assertTrue(any(reply[8:16]))
        with self.assertRaises(HubError) as wrong:
            self.h.command(Command.FORWARD, 8, query)
        self.assertEqual(wrong.exception.status, Outcome.INVALID)
        with self.assertRaises(HubError) as off:
            self.h.command(Command.FORWARD, 9, local(5, 4))
        self.assertEqual(off.exception.status, Outcome.RAIL_OFF)
        self.wait_active(0)


class LoaderPowerTopology(unittest.TestCase):
    def test_cassette_claim_never_powers_the_condenser(self):
        from triAct.loader.client import HubLoader, Op as LoaderOp
        from triAct.loader.test_contacts import ContactFixture

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plant = ContactFixture(root / "contacts", root / "outputs")
            with native_fixture(
                loader_sensors=plant.sensor, loader_actuators=plant.output
            ) as fixture:
                hub = fixture.connection
                port = hub.port(9)
                asyncio.run(plant.key())
                port.power_on(hub.info().generation)
                local = HubLoader(hub, port.window)
                # Reading either side of the loader must leave the AX09 motor off.
                state = local.command(LoaderOp.READ)
                deadline = time.monotonic() + 0.25
                while not (state.sensors & 1) and time.monotonic() < deadline:
                    time.sleep(0.002)
                    state = local.command(LoaderOp.READ)
                self.assertEqual(port.read().vm_mv, 0)
                self.assertEqual(os.pread(fixture.aux_permit.fileno(), 1, 0), b"0")
                claim = local.command(
                    LoaderOp.CLAIM,
                    boot=state.boot,
                    owner=123,
                    sequence=1,
                    argument=1500,
                )
                self.assertEqual(claim.status, 0)
                with self.assertRaises(RuntimeError):
                    port.enable_auxiliary()
                self.assertEqual(port.read().vm_mv, 0)
                self.assertEqual(
                    local.command(
                        LoaderOp.RELEASE, boot=state.boot, owner=123, sequence=2
                    ).status,
                    0,
                )
                with self.assertRaises(RuntimeError):
                    port.enable_auxiliary()
                self.assertEqual(port.read().vm_mv, 0)
                port.withdraw()

    def test_switched_card_reboots_while_retained_housekeeping_preserves_identity(self):
        from triAct.loader.client import HubLoader, Op as LoaderOp

        for source in ("ext-motion", "retained"):
            with (
                self.subTest(source=source),
                native_fixture(ax09_logic=source) as fixture,
            ):
                hub = fixture.connection
                p = hub.port(9)
                loader = HubLoader(hub, None)
                loader_boot = loader.command(LoaderOp.READ).boot
                boots = []
                for _ in range(2):
                    self.assertEqual(hub.info().active, 0)
                    self.assertEqual(loader.command(LoaderOp.READ).boot, loader_boot)
                    if source == "ext-motion":
                        with self.assertRaises(HubError) as idle:
                            p.read()
                        self.assertEqual(idle.exception.status, Outcome.NO_REPLY)
                    else:
                        self.assertEqual(p.read().vm_mv, 0)
                    p.power_on(hub.info().generation)
                    powered = p.read()
                    self.assertEqual(powered.vm_mv, 0)
                    boots.append(powered.boot)
                    p.enable_auxiliary()
                    deadline = time.monotonic() + 0.25
                    while not p.read().vm_mv and time.monotonic() < deadline:
                        time.sleep(0.005)
                    self.assertEqual(p.read().vm_mv, 12000)
                    p.withdraw()
                self.assertEqual(boots[0] == boots[1], source == "retained")


if __name__ == "__main__":
    unittest.main()
