"""Real BHMS/Unix/PTY and seven-phase ADC fixtures for the motion-time optical reader."""

import asyncio
from contextlib import AsyncExitStack
from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest
from . import objective_registration as reg
from . import objective_sensor as sensor
from .test_objective_registration import BOOT, UID, burst, served


class MotionReader(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = await AsyncExitStack().__aenter__()
        self.addAsyncCleanup(self.stack.aclose)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.lens = "10x"
        self.plant, address = await served(self.stack, root, lambda: self.lens)
        self.conn = await reg.connect(self.stack, address, UID, "fixture")
        self.record = dict(
            uid=UID,
            boot=BOOT,
            source="fixture",
            barrels={"4": {}, "10": {}, "40": {}},
            registered_utc=time.time() - 10,
            expires_utc=time.time() + 600,
        )
        self.start = await reg.sample(self.conn, UID, "fixture")

    async def probe(self, prev=None):
        return await reg.probe(
            self.conn, self.record, self.start if prev is None else prev
        )

    async def test_departure_transit_and_three_burst_registered_landing(self):
        seated = await self.probe()
        self.assertEqual((seated["state"], seated["objective"]), ("seated", "10x"))
        self.assertEqual(seated["bits"], [0, 1, 0, 1, 1])
        self.lens = None
        transit = await self.probe(seated)
        self.assertEqual((transit["state"], transit["objective"]), ("transit", None))
        self.assertGreater(transit["seat_epoch"], seated["seat_epoch"])
        self.assertEqual(transit["departure"], transit["raw"][-1])
        self.assertGreater(transit["seq"], seated["seq"])
        self.assertNotEqual(transit["challenge"], seated["challenge"])
        more = await self.probe(transit)
        self.assertEqual(more["seat_epoch"], transit["seat_epoch"])
        with self.assertRaises(ValueError):
            await reg.sample(self.conn, UID, "fixture")
        self.lens = "40x"
        landing = await self.probe(more)
        self.assertEqual((landing["state"], landing["objective"]), ("seated", "40x"))
        final = await reg.sample(self.conn, UID, "fixture")
        reg.continuous(landing, final)
        self.assertEqual(final["continuity_epoch"], self.start["continuity_epoch"])

    async def test_invalid_waveforms_keep_matched_evidence(self):
        def mismatch(row):
            row["raw"][1] = burst([1, 0, 0, 0, 0])

        def clipped(row):
            row["raw"][0][2][1] = 0

        def partial(row):
            row["raw"][0][2][1] = 400

        def impossible(row):
            row["raw"] = [burst([0, 0, 0, 1, 1]) for _ in range(3)]

        def stale_departure(row):
            row["departure"] = burst([1, 1, 1, 0, 0])

        def lie(row):
            row["objective"] = "10x"

        self.lens = None
        for mutate, message in (
            (mismatch, "changed during exposure"),
            (clipped, "clipped"),
            (partial, "partially shaded"),
            (impossible, "seat depth refused"),
            (stale_departure, "disagrees"),
            (lie, "disagrees"),
        ):
            with self.subTest(message=message):
                self.plant.mutate_reply = mutate
                with self.assertRaisesRegex(reg.ProbeError, message) as case:
                    await self.probe()
                self.assertEqual(case.exception.kind, "optics")
                self.assertEqual(len(case.exception.observation["raw"]), 3)
                self.assertEqual(case.exception.observation["state"], "invalid")

    async def test_replay_generation_service_reboot_and_time_fence(self):
        for key, value, kind in (
            ("seq", self.start["seq"], "continuity"),
            ("boot", "93" * 8, "registration"),
            ("continuity_epoch", 1, "continuity"),
            ("ms", 1100, "timeout"),
        ):
            with self.subTest(key=key):
                self.plant.mutate_reply = lambda row, k=key, v=value: row.update({k: v})
                with self.assertRaises(reg.ProbeError) as case:
                    await self.probe()
                self.assertEqual(case.exception.kind, kind)
        self.plant.mutate_reply = None
        changed = dict(self.start, service_epoch="1" * 32)
        with self.assertRaisesRegex(reg.ProbeError, "session"):
            await self.probe(changed)
        self.plant.fault = "silent"
        with self.assertRaisesRegex(reg.ProbeError, "timeout"):
            await self.probe()

    async def test_transient_electrical_loss_and_recovery_between_queries(self):
        self.lens = None
        mid = await self.probe()
        self.plant.fault = "line"
        await asyncio.sleep(0.03)
        self.plant.fault = None
        await asyncio.sleep(0.03)
        self.assertGreater(self.plant.monitor.continuity_epoch, mid["continuity_epoch"])
        with self.assertRaisesRegex(reg.ProbeError, "continuity"):
            await self.probe(mid)

    async def test_ordinary_final_read_rejects_one_clipped_lit_detector(self):
        self.plant.mutate_reply = lambda row: row["raw"][1][2].__setitem__(1, 0)
        with self.assertRaisesRegex(ValueError, "clipped"):
            await reg.sample(self.conn, UID, "fixture")

    async def test_no_continuity_field_legacy_seat_only_and_unregistered_barrel(self):
        self.plant.mutate_reply = lambda row: row.pop("continuity_epoch")
        legacy = await reg.sample(self.conn, UID, "fixture")
        self.assertEqual(legacy["objective"], "10x")
        self.assertEqual(legacy["continuity_epoch"], -1)
        with self.assertRaisesRegex(reg.ProbeError, "generation unavailable"):
            await self.probe(legacy)
        self.plant.mutate_reply = None
        self.record["barrels"].pop("10")
        with self.assertRaisesRegex(reg.ProbeError, "lacks this installation"):
            await self.probe()

    def test_background_monitor_fault_and_timing_edges(self):
        m = sensor.proof.Monitor()
        out = burst([0] * 5)
        m.update(out, 50)
        partial = deepcopy(out)
        partial[1][0] = 361
        m.update(partial, 45)
        self.assertEqual(m.continuity_epoch, 0)
        # A partially illuminated first channel must never hide a later failed strobe.
        corrupt = deepcopy(partial)
        corrupt[5][5] = 0
        m.update(corrupt, 45)
        m.update(corrupt, 45)
        self.assertEqual(m.continuity_epoch, 1)
        m.update(out, 251)
        self.assertEqual(m.continuity_epoch, 2)
        m.continuity_epoch = 0xFFFFFFFF
        m.update(corrupt, 45)
        self.assertEqual(m.continuity_epoch, 0xFFFFFFFF)


class StartupReader(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = await AsyncExitStack().__aenter__()
        self.addAsyncCleanup(self.stack.aclose)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.lens = "10x"
        self.plant, address = await served(
            self.stack, root, lambda: self.lens, cold=True
        )
        self.conn = await reg.connect(self.stack, address, UID, "fixture")
        self.record = dict(
            uid=UID,
            source="fixture",
            barrels={"10": {}, "40": {}},
            registered_utc=time.time() - 1,
            expires_utc=time.time() + 600,
        )

    async def startup(self, previous=None):
        return await reg.startup(self.conn, self.record, previous)

    async def test_cold_candidate_then_positive_release_and_independent_seat(self):
        first = await self.startup()
        self.assertEqual(
            (first["seat_epoch"], first["state"], first["candidate_objective"]),
            (0, "candidate", "10x"),
        )
        self.assertIsNone(first["departure"])
        self.assertIsNone(first["objective"])
        self.assertIsNone(first["reported_objective"])
        with self.assertRaises(ValueError):
            sensor.decode(first)
        with self.assertRaises(ValueError):
            await reg.sample(self.conn, UID, "fixture")
        still = await self.startup(first)
        self.assertEqual(still["seat_epoch"], 0)
        self.record["boot"] = first["boot"]
        self.lens = None
        departed = await self.startup(still)
        self.assertEqual(
            (departed["state"], departed["candidate_objective"]), ("transit", None)
        )
        self.assertGreater(departed["seat_epoch"], first["seat_epoch"])
        self.assertEqual(departed["departure"], departed["raw"][-1])
        self.lens = "10x"
        landing = await reg.probe(self.conn, self.record, departed)
        final = await reg.sample(self.conn, UID, "fixture")
        reg.continuous(landing, final)
        self.assertEqual(final["objective"], first["candidate_objective"])
        self.assertEqual(landing["seat_epoch"], departed["seat_epoch"])
        warm = await self.startup(final)
        self.assertEqual(
            (
                warm["candidate_objective"],
                warm["reported_objective"],
                warm["objective"],
            ),
            ("10x", "10x", None),
        )
        with self.assertRaises(ValueError):
            sensor.decode(warm)

    async def test_cold_rejects_corrupt_ambiguous_and_unknown_barrel(self):
        for change, reason in (
            (lambda row: row.update(objective="10x"), "unearned"),
            (lambda row: row["raw"][0][0].__setitem__(0, 1023), "clipped"),
            (
                lambda row: row["raw"][0].__setitem__(1, [400, 696, 696, 696, 696, 46]),
                "shaded",
            ),
            (
                lambda row: row["raw"].__setitem__(2, burst([0, 0, 0, 0, 0])),
                "changed during",
            ),
            (lambda row: row.update(raw=[burst([1, 1, 0, 1, 1])] * 3), "one-hot"),
            (lambda row: row.pop("continuity_epoch"), "generation unavailable"),
        ):
            self.plant.mutate_reply = change
            with self.subTest(reason=reason), self.assertRaisesRegex(
                reg.ProbeError, reason
            ) as case:
                await self.startup()
            self.assertEqual(case.exception.kind, "optics")
        self.plant.mutate_reply = None
        self.lens = "4x"
        with self.assertRaisesRegex(reg.ProbeError, "lacks this installation"):
            await self.startup()

    async def test_live_boot_pinned_after_first_diagnostic(self):
        self.record["boot"] = "de" * 8
        anchor = await self.startup()
        self.plant.boot = "51" * 8
        with self.assertRaisesRegex(reg.ProbeError, "session"):
            await self.startup(anchor)
        self.plant.boot = anchor["boot"]
        self.plant.mutate_reply = lambda row: row.update(continuity_epoch=2)
        with self.assertRaisesRegex(reg.ProbeError, "continuity"):
            await self.startup(anchor)
        self.plant.mutate_reply = None
        self.record["expires_utc"] = time.time() - 1
        with self.assertRaisesRegex(reg.ProbeError, "expired"):
            await self.startup()
