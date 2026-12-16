"""Native C wire/PTY + real BHMS integration; all ADC samples are deterministic fixtures."""

import asyncio
from dataclasses import replace
import ctypes as ct
import importlib
import os
from pathlib import Path
import select
import subprocess
import tempfile
import threading
import time
import unittest

W = importlib.import_module("triAct.firmware.focus-sensor.witness")
E = importlib.import_module("triAct.firmware.focus-sensor.endpoint")
HERE = Path(__file__).resolve().parent
UID = "0123456789abcdef"


class Decoder(ct.Structure):
    _fields_ = [("data", ct.c_uint8 * 22), ("used", ct.c_uint)]


class Measurement(ct.Structure):
    _fields_ = [
        ("uid", ct.c_uint8 * 8),
        ("boot", ct.c_uint64),
        ("sequence", ct.c_uint32),
        ("start_us", ct.c_uint64),
        ("end_us", ct.c_uint64),
        ("adc", (ct.c_uint16 * 4) * 3),
    ]


class Rack:
    def __init__(self, lib, station=None):
        self.station = station
        self.in_park = False
        self.lib = lib
        self.m, self.s = os.openpty()
        self.tty = os.ttyname(self.s)
        self.flag = 0.0
        self.fault = None
        self.stop = threading.Event()
        self.n = 0
        self.prev_nonce = None
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(0.5)
        if self.m >= 0:
            os.close(self.m)
        os.close(self.s)

    def serve(self):
        decoder = Decoder()
        nonce = (ct.c_uint8 * 16)()
        while not self.stop.is_set():
            if not select.select([self.m], [], [], 0.02)[0]:
                continue
            data = os.read(self.m, 128)
            for ch in data:
                kind = self.lib.focus_request_byte(ct.byref(decoder), ch, nonce)
                if not kind:
                    continue
                self.n += 1
                f = self.fault
                self.fault = None
                if f == "disconnect":
                    os.close(self.m)
                    self.m = -1
                    return
                a = Measurement()
                a.uid[:] = bytes.fromhex(
                    UID if f != "other_uid" else "1123456789abcdef"
                )
                a.boot = 88 if f == "reboot" else 77
                a.sequence = self.n - (1 if f == "stale_seq" else 0)
                a.start_us = (self.n - 1 if f == "stale_clock" else self.n) * 20000
                time.sleep(0.0025)
                a.end_us = a.start_us + 1850
                shadow, parked = (
                    self.station() if self.station else (self.flag, self.in_park)
                )
                rows = [
                    [2785, 2, 4092, 1920],
                    [round(385 + 2400 * shadow), 540, 2090, 1920],
                    [2783, 1, 4093, 1919],
                ]
                edits = {
                    "open_eol": (0, 0, 4095),
                    "short_signal": (0, 0, 0),
                    "open_led": (1, 1, 0),
                    "short_led": (1, 2, 550),
                    "off_leak": (2, 1, 250),
                    "supply": (1, 3, 850),
                    "ambient": (2, 0, 2510),
                }
                if f in edits:
                    i, j, v = edits[f]
                    rows[i][j] = v
                for row, vs in zip(a.adc, rows):
                    row[:] = vs
                out = (ct.c_uint8 * (85 if kind == 2 else 82))()

                def encode(n):
                    if kind == 2:
                        phases = {
                            "welded": (0, 3, 0),
                            "open_park": (0, 0, 0),
                            "bounce": (0, 255, 0),
                            "short_park": (2, 2, 2),
                        }.get(f, (0, 2 if parked else 1, 0))
                        self.lib.focus_park_reply(
                            out, n, ct.byref(a), (ct.c_uint8 * 3)(*phases)
                        )
                    else:
                        self.lib.focus_reply(out, n, ct.byref(a))

                if f == "old_then_valid":
                    encode(self.prev_nonce)
                    os.write(self.m, bytes(out))
                encode(nonce)
                self.prev_nonce = (ct.c_uint8 * 16).from_buffer_copy(bytes(nonce))
                if f == "corrupt_then_valid":
                    bad = bytearray(out)
                    bad[-1] ^= 1
                    os.write(self.m, b"junk" + bad)
                if f == "slow":
                    time.sleep(0.13)
                if f != "timeout":
                    os.write(self.m, bytes(out)[:31])
                    os.write(self.m, bytes(out)[31:])


def build_wire(directory):
    out = Path(directory) / "wire.so"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fPIC",
            "-shared",
            str(HERE / "wire.c"),
            "-o",
            str(out),
        ],
        check=True,
    )
    lib = ct.CDLL(str(out))
    lib.focus_byte.restype = ct.c_bool
    lib.focus_byte.argtypes = [ct.POINTER(Decoder), ct.c_uint8, ct.POINTER(ct.c_uint8)]
    lib.focus_reply.argtypes = [
        ct.POINTER(ct.c_uint8),
        ct.POINTER(ct.c_uint8),
        ct.POINTER(Measurement),
    ]

    lib.focus_request_byte.argtypes = lib.focus_byte.argtypes
    lib.focus_request_byte.restype = ct.c_int
    lib.focus_park_reply.argtypes = [*lib.focus_reply.argtypes, ct.POINTER(ct.c_uint8)]
    return lib


class SensorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.c = build_wire(cls.build.name)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.r = Rack(self.c)
        self.addCleanup(self.r.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        t = W.utc()
        self.cal = W.Calibration(
            UID, "stand-01", "clamp-w1", 2400, 0, t - 5, t + 3600, "a" * 64, "b" * 64
        )

    def take(self, profile=True):
        owner = W.FocusWitness(self.r.tty, UID, self.cal if profile else None)
        self.addCleanup(owner.close)
        return owner

    def test_separate_park_contacts_share_nonce_clock_with_optical_samples(self):
        reader = self.take()
        first = reader.sample(park=True)
        self.assertEqual(first["park_state"], "outside")
        self.r.in_park = True
        second = reader.sample(park=True)
        self.assertEqual(
            (second["contact_phases"], second["park_state"], second["state"]),
            ([0, 2, 0], "inside", "clear"),
        )
        self.assertEqual(reader.sample()["sequence"], second["sequence"] + 1)
        self.assertNotIn("park_state", reader.last)
        for fault in ("welded", "open_park", "bounce", "short_park"):
            self.r.fault = fault
            self.assertEqual(reader.sample(park=True)["park_state"], "invalid")

    def test_owner_and_fresh_classification_and_consumer(self):
        driver = self.take()
        with self.assertRaises(BlockingIOError):
            self.take()
        a = driver.sample("e" * 32)
        self.assertEqual(a["state"], "clear")
        self.r.flag = 0.50
        self.r.fault = "old_then_valid"
        b = driver.sample()
        self.assertAlmostEqual(b["normalized_shadow"], 0.5, delta=0.002)
        self.r.flag = 1.0
        self.r.fault = "corrupt_then_valid"
        c = driver.sample()
        self.assertEqual(c["state"], "blocked")
        bind = dict(
            challenge=c["challenge"],
            uid=UID,
            boot=c["boot"],
            reader_epoch=c["reader_epoch"],
            calibration_id=self.cal.revision,
            after_sequence=b["sequence"],
        )
        self.assertEqual(W.consume(c, **bind), c)
        for patch in (
            {"challenge": a["challenge"]},
            {"after_sequence": c["sequence"]},
            {"reader_epoch": "other"},
            {"host_boot": "other"},
            {"now_ns": c["valid_until_monotonic_ns"] + 1},
            {"calibration_id": "old"},
        ):
            with self.assertRaises(W.WitnessError):
                W.consume(c, **(bind | patch))

    def test_distinguishes_electrical_faults_and_restoration(self):
        driver = self.take()
        for f in (
            "open_eol",
            "short_signal",
            "open_led",
            "short_led",
            "off_leak",
            "supply",
            "ambient",
        ):
            with self.subTest(f=f):
                self.r.fault = f
                obs = driver.sample()
                self.assertEqual(obs["state"], "invalid")
                self.assertNotEqual(obs["health"], "healthy")
                self.assertIsNone(obs["normalized_shadow"])
        self.assertEqual(driver.sample()["state"], "clear")
        self.assertEqual(driver.last_health, "healthy")

    def test_wrong_uid_boot_duplicated_sequence_clock_or_silence_fences(self):
        for f in ("other_uid", "reboot", "stale_seq", "stale_clock", "timeout", "slow"):
            with self.subTest(f=f):
                driver = self.take()
                driver.sample()
                self.r.fault = f
                with self.assertRaises(W.WitnessError):
                    driver.sample()
                with self.assertRaisesRegex(W.WitnessError, "fenced"):
                    driver.sample()
                self.assertIsNone(driver.last)
                driver.close()
                if f == "slow":
                    time.sleep(0.05)

    def test_disconnect_and_bad_request_crc(self):
        import termios
        import tty

        tty.setraw(self.r.s, when=termios.TCSANOW)
        msg = b"FHQ1" + b"\x00" * 16
        broken = bytearray(msg + W.tag(msg))
        broken[-1] ^= 1
        os.write(self.r.s, broken)
        time.sleep(0.02)
        self.assertEqual(self.r.n, 0)
        driver = self.take()
        driver.sample()
        self.r.fault = "disconnect"
        with self.assertRaises(W.WitnessError):
            driver.sample()
        self.assertEqual(driver.last_health, "disconnected_or_fenced")

    def test_commissioning_records_bound_to_uid_mount_and_expiry(self):
        driver = self.take(False)
        self.assertEqual(driver.sample()["state"], "uncalibrated")
        clear = W.record(driver, "clear", "stage", "mount-a")
        self.r.flag = 1.0
        dark = W.record(driver, "blocked", "stage", "mount-a")
        profile = W.commission(clear, dark, 2.0)
        self.assertEqual(profile.uid, UID)
        self.assertGreater(profile.bright_delta - profile.blocked_delta, 2300)
        for corrupted in (
            dict(dark, mount_id="other"),
            dict(dark, state="clear"),
            dict(dark, acquired_utc=0),
        ):
            with self.assertRaises(W.WitnessError):
                W.commission(clear, corrupted, 2.0)
        for bad in (replace(profile, uid="0" * 16), replace(profile, expires_utc=0)):
            with self.assertRaises(W.WitnessError):
                bad.check(UID)

    def test_bhms_operation_key_replay_is_historical_and_new_nonce_is_measured(self):
        from bhms.client import Client

        driver = self.take()
        path = Path(self.temp.name)
        target = "unix:" + str(path / "test.sock")
        server = E.build_server(driver, path / "state")

        async def work():
            listener = await server.listen(target)
            try:
                async with await Client.connect(target, strict=True) as client:
                    self.assertEqual(
                        (
                            await client.properties_read("focus-home", "sensor_uid")
                        ).observation.value,
                        UID,
                    )

                    async def observe(key, nonce):
                        op = (
                            await client.actions_invoke(
                                "focus-home",
                                "observe",
                                {"challenge": nonce},
                                operation_key=key,
                                wait_ms=500,
                            )
                        ).operation
                        while not op.settled:
                            op = (
                                await client.operations_wait(op.operation_id, 500)
                            ).operation
                        self.assertEqual(op.state, "completed", op.error)
                        return op.result

                    first = await observe("capture-a", "0" * 32)
                    old = await observe("capture-a", "0" * 32)
                    self.assertEqual(first, old)
                    self.assertEqual(self.r.n, 1)
                    self.r.flag = 1
                    new = await observe("capture-b", "1" * 32)
                    self.assertEqual(new["state"], "blocked")
                    self.assertEqual(self.r.n, 2)
                    self.assertGreater(new["sequence"], old["sequence"])
                    self.r.fault = "open_eol"
                    fault = await observe("capture-c", "2" * 32)
                    self.assertEqual(fault["state"], "invalid")
                    self.assertIsNone(fault["normalized_shadow"])
            finally:
                await listener.close()
                await server.close()

        asyncio.run(work())


if __name__ == "__main__":
    unittest.main()
