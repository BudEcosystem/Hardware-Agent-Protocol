"""Camera evidence and BHMS controls for the nine-axis simulated stand profile."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from .exposure import run_exposure_demo
from .micrometer import run_job
from .micrometer_bench import Instrument, bench
from .micrometer_vision import focus_score, observe
from .stand_optics import AXES, NOMINAL, OPTICS


class OpticalStandTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def test_nine_axis_commands_limits_and_captured_effects(self):
        async def exercise():
            async with bench(self.root, 7) as desc, Instrument.connect(desc) as cam:
                self.assertEqual(desc["pod_axes"], AXES)
                self.assertEqual(
                    {k: (await cam.observe())[k] for k in NOMINAL}, NOMINAL
                )
                for axis, rev in (
                    ("focus_fine", 0.12),
                    ("focus_coarse", 0.003),
                    ("stage_x_knob", 0.008),
                    ("stage_y_knob", 0.004),
                ):
                    self.assertEqual(
                        (await cam.turn(axis, rev))["pod_axis"], AXES[axis]
                    )
                self.assertEqual((await cam.objective(20))["pod_axis"], "AX05")
                await cam.objective(10)
                nominal_hash = await cam.fingerprint()

                def energy(im):
                    return focus_score(im) / (np.median(im) - 200) ** 2

                nominal = (await cam.snap())[1]
                _, id0 = await cam.invoke(OPTICS, "set_brightness_pct", {"value": 24})
                self.assertEqual(id0["device"], OPTICS)
                dim = (await cam.snap())[1]
                self.assertLess(np.median(dim), 0.55 * np.median(nominal))
                self.assertGreater(np.median(dim), 800)
                self.assertNotEqual(nominal_hash, await cam.fingerprint())
                self.assertEqual(
                    (await cam.set_optic("brightness_pct", 60))["pod_axis"], "AX06"
                )
                self.assertEqual(
                    (await cam.set_optic("iris_pct", 20))["pod_axis"], "AX07"
                )
                iris = (await cam.snap())[1]
                self.assertLess(energy(iris), 0.65 * energy(nominal))
                await cam.set_optic("iris_pct", 70)
                self.assertEqual(
                    (await cam.set_optic("condenser_mm", 2))["pod_axis"], "AX09"
                )
                defocused = (await cam.snap())[1]
                self.assertLess(energy(defocused), 0.6 * energy(nominal))
                self.assertLess(np.median(defocused), 0.65 * np.median(nominal))
                await cam.set_optic("condenser_mm", 0)
                self.assertEqual(
                    (await cam.set_optic("beam_path", "ocular"))["pod_axis"], "AX08"
                )
                occulted = (await cam.snap())[1]
                self.assertLess(np.std(occulted), 20)
                self.assertAlmostEqual(float(np.mean(occulted)), 200, delta=1)
                await cam.set_optic("beam_path", "camera")
                restored = (await cam.snap())[1]
                self.assertAlmostEqual(
                    float(np.median(restored)), float(np.median(nominal)), delta=2
                )
                self.assertEqual(await cam.fingerprint(), nominal_hash)
                self.assertAlmostEqual(observe(restored)["pitch_px"], 10.0, delta=0.05)
                before = await cam.optical_state()
                for c, v in (
                    ("iris_pct", 19.99),
                    ("brightness_pct", 101),
                    ("condenser_mm", -2.1),
                    ("beam_path", "side"),
                    ("brightness_pct", float("nan")),
                    ("iris_pct", True),
                ):
                    with self.assertRaises(ValueError):
                        await cam.set_optic(c, v)
                self.assertEqual(before, await cam.optical_state())
                for device_id, action, args in (
                    (cam.knobs, "turn", {"knob": "focus_coarse", "revolutions": 0.3}),
                    (cam.scope, "set_z", {"z": 150}),
                    (cam.scope, "move_stage", {"x": 100, "y": 1024}),
                    (cam.scope, "set_objective", {"index": 3}),
                ):
                    with self.assertRaisesRegex(RuntimeError, "failed"):
                        await cam.invoke(device_id, action, args)
                client = cam.clients[OPTICS]
                with self.assertRaises(Exception) as invalid:
                    await client.actions_invoke(
                        OPTICS,
                        "set_iris_pct",
                        {"value": 0},
                        operation_key="outside-iris-travel",
                    )
                self.assertIn("minimum", str(invalid.exception).lower())

        asyncio.run(exercise())

    def test_exposure_feedback_matches_saved_pixels(self):
        events = []
        result = run_exposure_demo(self.root, events.append)
        steps = result["steps"]
        self.assertGreater(len(steps), 1)
        self.assertEqual(steps[-1]["median_counts"], 2450)
        files = {
            e["frame"]: self.root / e["raw_frame"]
            for e in events
            if e["kind"] == "frame"
        }
        for s in steps:
            self.assertEqual(s["median_counts"], np.median(np.load(files[s["frame"]])))
        dark = np.load(files[result["blocked_frame"]])
        self.assertEqual(float(np.median(dark)), result["dark_counts"])
        self.assertGreater(result["final_contrast"], 0.9 * result["reference_contrast"])
        self.assertEqual(
            result["reference_ring_spacing_px"], result["final_ring_spacing_px"]
        )
        self.assertEqual(result["reference_pitch_px"], result["final_pitch_px"])
        self.assertEqual(json.loads((self.root / "exposure.json").read_text()), result)

    def test_external_optical_change_invalidates_inflight_series(self):
        async def exercise():
            loop = asyncio.get_running_loop()
            async with (
                bench(self.root / "stand", 7) as desc,
                Instrument.connect(desc) as outsider,
            ):
                seen = []

                async def disrupt():
                    await outsider.set_optic("brightness_pct", 25)
                    await outsider.set_optic("brightness_pct", 60)

                def event(row):
                    if row["kind"] == "frame" and not seen:
                        seen.append(row)
                        asyncio.run_coroutine_threadsafe(disrupt(), loop).result(
                            timeout=5
                        )

                with self.assertRaisesRegex(RuntimeError, "optical change"):
                    await asyncio.to_thread(
                        run_job,
                        self.root / "failed",
                        event,
                        bench_manifest=self.root / "stand" / "bench.json",
                    )
                self.assertFalse((self.root / "failed" / "measurement.json").exists())
                self.assertTrue(seen)

        asyncio.run(exercise())
