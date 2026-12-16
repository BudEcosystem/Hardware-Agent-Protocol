"""End-to-end checks on applied STEP pulses, serial receipts and optical evidence."""

import asyncio
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

import numpy as np

from .micrometer import JobCancelled
from .micrometer_vision import observe
from .rack_survey import AXES, rack_instrument, run_rack_job


class NativeRack(unittest.TestCase):
    def test_survey_recomputes_from_raw_frames_and_exercises_every_pod(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            events = []
            result = run_rack_job(
                root / "run", events.append, calibration_dir=root / "memory"
            )
            moves = [row["operation"] for row in events if row["kind"] == "move"]
            self.assertEqual({move["pod_axis"] for move in moves}, set(AXES.values()))
            self.assertTrue(
                all(move["result"]["motor_permit"] is False for move in moves)
            )
            for move in moves:
                self.assertEqual(move["pod_axis"], move["result"]["hub_port"])
                self.assertLess(move["result"]["vm_off_mv"], 1000)
            self.assertEqual(len({move["id"] for move in moves}), len(moves))
            self.assertTrue(any(move["action"] == "trim_relative" for move in moves))
            frame = next(
                row
                for row in events
                if row.get("raw_frame") and row["frame"] == result["frame"]
            )
            pixels = np.load(root / "run" / frame["raw_frame"], allow_pickle=False)
            self.assertEqual(
                hashlib.sha256(pixels.tobytes()).hexdigest(), frame["pixel_sha256"]
            )
            reading = observe(pixels)
            distance = reading["spacing_px"] * 10 / reading["pitch_px"]
            self.assertAlmostEqual(
                distance, result["value"], delta=result["uncertainty"]
            )
            self.assertAlmostEqual(distance, 49.0, delta=0.22)
            self.assertEqual(result["measurement_state"]["objective"], 20)

    def test_gemko_chooses_a_field_that_fits_both_complete_rings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for seed, spacing, magnification in ((0, 42, 40), (10, 53, 10)):
                with self.subTest(seed=seed):
                    events = []
                    run = root / str(seed)
                    result = run_rack_job(
                        run,
                        events.append,
                        seed=seed,
                        stand="gemko",
                        calibration_dir=root / "memory",
                    )
                    frames = [e for e in events if e.get("raw_frame")]
                    self.assertEqual(
                        {e["state"]["objective"] for e in frames}, {4, 10, 40}
                    )
                    self.assertEqual(
                        result["measurement_state"]["objective"], magnification
                    )
                    self.assertEqual(result["drive_backend"]["stand"], "gemko")
                    self.assertAlmostEqual(
                        result["value"], spacing, delta=result["uncertainty"]
                    )
                    fallback = any(
                        e["kind"] == "decision"
                        and "40× field cannot resolve" in e["message"]
                        for e in events
                    )
                    self.assertEqual(fallback, magnification == 10)

    def test_stop_between_detents_preserves_partial_travel_and_cuts_motor(self):
        async def exercise(root):
            requested = False
            async with rack_instrument(root, 7, lambda: requested) as device:
                rack = device.rack

                async def interrupt():
                    nonlocal requested
                    channel = rack.channels["objective"]
                    while (
                        int.from_bytes(
                            os.pread(channel.plant.fileno(), 8, 0),
                            "little",
                            signed=True,
                        )
                        < 1
                    ):
                        await asyncio.sleep(0.002)
                    requested = True

                flag = asyncio.create_task(interrupt())
                try:
                    with self.assertRaises(JobCancelled):
                        await asyncio.wait_for(device.objective(20), timeout=5)
                finally:
                    flag.cancel()
                    await asyncio.gather(flag, return_exceptions=True)
                count = rack.channels["objective"].position
                self.assertTrue(0 < count < 85, count)
                self.assertEqual(rack.scene.between_detents, {"objective"})
                self.assertTrue(rack.scene.scope.optics_moving())
                ch = rack.channels["objective"]
                permit = (
                    await ch.client.properties_read(
                        ch.device, "motor_permit", fresh=True
                    )
                ).observation
                self.assertIs(permit.value, False)

        with tempfile.TemporaryDirectory() as temp:
            asyncio.run(exercise(Path(temp)))
