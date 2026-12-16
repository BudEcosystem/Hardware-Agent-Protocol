"""Exercise the real local BHMS transports, camera artifacts and geometric job."""

import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from .micrometer import Calibration, JobCancelled, run_job
from .micrometer_bench import Instrument, bench
from .micrometer_vision import focus_score, observe


class OperatingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def acquire(self, run, seed=7, **kwargs):
        events = []
        result = run_job(self.root / run, events.append, seed=seed, **kwargs)
        return result, events

    def test_pixels_reproduce_focus_measurement_and_seeded_trace(self):
        result, events = self.acquire("first", calibration_dir=self.root / "memory-a")
        repeated, replay = self.acquire(
            "second", calibration_dir=self.root / "memory-b"
        )
        self.assertEqual(result, repeated)
        frames = [e for e in events if e["kind"] == "frame"]
        self.assertEqual(
            [e["pixel_sha256"] for e in frames],
            [e["pixel_sha256"] for e in replay if e["kind"] == "frame"],
        )
        self.assertEqual([e["seq"] for e in events], list(range(1, 1 + len(events))))
        self.assertEqual({e["state"]["objective"] for e in frames}, {10, 20})
        self.assertEqual(len({e["frame_id"] for e in frames}), len(frames))
        self.assertGreater(len({e["state"]["z_um"] for e in frames}), 9)
        for frame in frames:
            pixels = np.load(
                self.root / "first" / frame["raw_frame"], allow_pickle=False
            )
            self.assertEqual(
                hashlib.sha256(pixels.tobytes()).hexdigest(), frame["pixel_sha256"]
            )
            self.assertAlmostEqual(focus_score(pixels), frame["sharpness"], places=3)
            with Image.open(self.root / "first" / frame["frame"]) as preview:
                np.testing.assert_array_equal(
                    np.asarray(preview), np.rint(pixels * (255 / 4095)).astype("uint8")
                )
        last = frames[-1]
        view = observe(
            np.load(self.root / "first" / last["raw_frame"], allow_pickle=False)
        )
        self.assertAlmostEqual(
            view["spacing_px"] * 10.0 / view["pitch_px"], result["value"], places=2
        )
        self.assertAlmostEqual(result["value"], 49.0, delta=result["uncertainty"])
        self.assertLess(np.linalg.norm(np.array(view["center_px"]) - 128), 3)
        decisions = [e for e in events if "selected_frame" in e]
        self.assertEqual(len(decisions), 2)
        for choice in decisions:
            chosen = next(e for e in frames if e["frame"] == choice["selected_frame"])
            available = [
                e
                for e in frames
                if e["message"].startswith("Focus sample")
                and e["state"]["objective"] == chosen["state"]["objective"]
            ]
            self.assertEqual(
                chosen["sharpness"], max(e["sharpness"] for e in available)
            )
        with self.assertRaises(FileExistsError):
            self.acquire("first")
        with self.assertRaises(ValueError):
            observe(np.full((256, 256), 2048, dtype="uint16"))

    def test_memory_reuse_and_manual_invalidation(self):
        original, _ = self.acquire("original")
        measured, second = self.acquire("reused", seed=42)
        self.assertAlmostEqual(measured["value"], 41, delta=measured["uncertainty"])
        self.assertTrue(any(e.get("calibration") == "reused" for e in second))
        self.assertTrue(any(e.get("calibration") == "scale_checked" for e in second))
        memory = Calibration(
            self.root / "calibrations", original["calibration_fingerprint"]
        )
        prior = memory.read()
        memory.invalidate("Operator repositioned the fixture")
        invalid = memory.read()
        self.assertNotIn("stage_matrix_10x", invalid)
        self.assertNotIn("pose", invalid)
        self.assertEqual(invalid["scales"], prior["scales"])
        with self.assertRaisesRegex(RuntimeError, "invalidated"):
            memory.save(prior, {})
        _, new = self.acquire("reacquire")
        self.assertTrue(any(e.get("calibration") == "invalidated" for e in new))
        self.assertFalse(any(e.get("calibration") == "reused" for e in new))
        self.assertIn("stage_matrix_10x", memory.read())

    def test_command_boundary_interrupts(self):
        events = []
        with self.assertRaises(JobCancelled):
            run_job(
                self.root / "cancelled",
                events.append,
                cancel=lambda: sum(e["kind"] == "frame" for e in events) >= 2,
            )
        self.assertEqual(events[-1]["kind"], "frame")
        self.assertFalse((self.root / "cancelled" / "measurement.json").exists())
        self.assertTrue(
            json.loads((self.root / "cancelled" / "bench.json").read_text())["closed"]
        )
        prior, _ = self.acquire("registered")
        memory = Calibration(
            self.root / "calibrations", prior["calibration_fingerprint"]
        )

        def adjust(event):
            if event["kind"] == "frame":
                memory.invalidate("Human manually turned the wheel")

        with self.assertRaisesRegex(RuntimeError, "invalidated"):
            run_job(self.root / "disturbed", adjust)
        self.assertFalse((self.root / "disturbed" / "measurement.json").exists())

    def test_external_bench_can_be_operated_independently(self):
        async def exercise():
            async with bench(self.root / "instrument", 0) as desc:
                async with Instrument.connect(desc) as control:
                    start = await control.observe()
                    response = await control.turn("stage_x_knob", 0.025)
                    self.assertEqual(response["action"], "turn")
                    self.assertGreater(
                        (await control.observe())["x_um"] - start["x_um"], 10
                    )
                    await control.objective(20)
                    self.assertEqual((await control.observe())["objective"], 20)
                    fid, image, _ = await control.snap()
                    self.assertEqual(image.dtype, np.uint16)
                    self.assertTrue(
                        (self.root / "instrument" / "raw" / f"{fid}.npy").is_file()
                    )
                    with self.assertRaises(ValueError):
                        await control.turn("focus_coarse", 0.5)
                result, events = await asyncio.to_thread(
                    self.acquire,
                    "client",
                    bench_manifest=self.root / "instrument" / "bench.json",
                )
                self.assertAlmostEqual(result["value"], 42, delta=result["uncertainty"])
                f = next(e for e in events if e["kind"] == "frame")
                self.assertEqual(
                    (self.root / "client" / f["raw_frame"]).read_bytes(),
                    (self.root / "instrument" / f["raw_frame"]).read_bytes(),
                )
                # Read the same endpoint with a fresh SDK session after the automated job.
                async with Instrument.connect(desc) as control:
                    await control.turn("stage_y_knob", 0.035)
                _, second = await asyncio.to_thread(
                    self.acquire,
                    "client-2",
                    bench_manifest=self.root / "instrument" / "bench.json",
                )
                self.assertTrue(
                    any(e.get("calibration") == "invalidated" for e in second)
                )

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
