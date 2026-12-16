import copy
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np

from .camera_focus import CAMERA_FIELDS
from .stage_registration import calibrate_stage, image_shift, plan_shift, verify_shift


class StageImages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        noise = np.random.default_rng(7).uniform(180, 3600, (224, 256))
        self.field = (noise + np.roll(noise, 1, 0) + np.roll(noise, 1, 1)) / 3
        self.origin = time.time() - 10
        self.keys = [f"frame-{i}" for i in range(6)]
        self.positions = [(0, 0), (20, 0), (0, 0), (0, 20), (0, 0), (10, 10)]
        self.frames = [self.frame(i, p) for i, p in enumerate(self.positions)]

    def frame(self, i, position, slip=(0, 0)):
        x, y = position
        dx, dy = round(-0.6 * x + 0.2 * y) + slip[0], round(0.2 * x + 0.4 * y) + slip[1]
        raw = self.field[30 - dy : 158 - dy, 40 - dx : 200 - dx].astype("<u2").copy()
        name = f"ref{i}.npy"
        np.save(self.root / name, raw)
        m = {k: 0 for k in CAMERA_FIELDS}

        def iso(seconds):
            return datetime.fromtimestamp(seconds, timezone.utc).isoformat()

        m.update(
            camera_id="camera-A",
            serial="cam",
            stream_epoch="stream",
            height=128,
            width=160,
            valid_bits=12,
            storage_bits=16,
            fourcc="YYYY",
            byte_order="little",
            valid_bit_alignment="lsb",
            sha256=hashlib.sha256(raw.tobytes()).hexdigest(),
            sequence=3 * i + 2,
            barrier_sequence=3 * i + 1,
            device_timestamp_us=300 * i + 2,
            barrier_device_timestamp_us=300 * i + 1,
            request_utc=iso(self.origin + i * 0.3),
            pull_utc=iso(self.origin + i * 0.3 + 0.02),
            frame_id=f"id-{i}",
            operation_id=f"op-{i}",
        )
        spindles = {}
        for a, n in (("AX01", -40), ("AX03", x), ("AX04", y), ("AX05", 40)):
            spindles[a] = dict(
                uid=a, boot=1, absolute_pulses=n, encoder_edges=round(n * 0.23)
            )
        return dict(
            sensor=m,
            frame=name + ".png",
            raw_frame=name,
            stage_reference=dict(
                evidence="fixture",
                fingerprint="mount",
                objective="40",
                custody=dict(stage="slide", revision=2),
                spindles=spindles,
            ),
        )

    def fit(self):
        return calibrate_stage(self.root, self.keys, self.frames)

    def test_rotated_rectangular_grid_and_independent_pair(self):
        model = self.fit()
        np.testing.assert_allclose(
            model["matrix_px_per_pulse"], [[-0.6, 0.2], [0.2, 0.4]], atol=0.01
        )
        fresh = [self.frame(6, (0, 0)), self.frame(7, (10, 10))]
        plan = plan_shift(self.root, model, fresh, [-4, 6])
        self.assertEqual(plan["relative_pulses"], [10, 10])
        after = self.frame(8, (20, 20))
        verified = verify_shift(self.root, plan, [fresh[1], after])
        self.assertEqual(verified["status"], "verified")
        wrong = self.frame(8, (20, 20), slip=(-4, 0))
        self.assertEqual(
            verify_shift(self.root, plan, [fresh[1], wrong])["status"],
            "outside tolerance",
        )
        with self.assertRaisesRegex(ValueError, "planned spindle"):
            verify_shift(self.root, plan, [fresh[1], self.frame(8, (20, 10))])
        with self.assertRaisesRegex(ValueError, "rectangle"):
            plan_shift(self.root, model, fresh, [20, 20])
        with self.assertRaisesRegex(ValueError, "new verification pair"):
            plan_shift(self.root, model, [self.frames[0], self.frames[5]], [-4, 6])
        fresh[1] = self.frame(7, (10, 10), slip=(4, 0))
        with self.assertRaisesRegex(ValueError, "disagrees"):
            plan_shift(self.root, model, fresh, [-4, 6])

    def test_return_error_diagonal_and_backlash(self):
        self.frames[5] = self.frame(5, (10, 10), slip=(3, 0))
        with self.assertRaisesRegex(ValueError, "two-axis move"):
            self.fit()
        self.frames[2] = self.frame(2, (0, 0), slip=(-2, 0))
        with self.assertRaisesRegex(ValueError, "return"):
            self.fit()

    def test_single_axis_periodic_and_flat_fields(self):
        rng = np.random.default_rng(3)
        for f in (
            np.tile(rng.uniform(size=(1, 96)), (96, 1)),
            np.tile(rng.uniform(size=(6, 8)), (16, 12)),
            np.ones((96, 96)),
        ):
            with self.assertRaises(ValueError):
                image_shift(f, np.roll(f, 5, axis=1), 1)
        b = rng.uniform(size=(128, 128))
        with self.assertRaises(ValueError):
            image_shift(b, np.roll(b, 26, axis=1), 1)

    def test_frame_hash_epoch_custody_sensor_and_axes(self):
        original = copy.deepcopy(self.frames[1])
        for key, value in (
            ("gain_pct", 2),
            ("stream_epoch", "later"),
            ("sha256", "f" * 64),
            ("barrier_sequence", 100),
        ):
            self.frames[1]["sensor"][key] = value
            with self.assertRaises(ValueError):
                self.fit()
            self.frames[1] = copy.deepcopy(original)
        self.frames[1]["stage_reference"]["custody"]["revision"] += 1
        with self.assertRaisesRegex(ValueError, "custody"):
            self.fit()
        self.frames[1] = copy.deepcopy(original)
        self.frames[1]["stage_reference"]["spindles"]["AX03"]["encoder_edges"] = 0
        with self.assertRaisesRegex(ValueError, "encoder"):
            self.fit()
