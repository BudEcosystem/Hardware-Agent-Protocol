"""Raw camera files of a synthetic ruled, inert optical reference."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from .optical_quality import (
    measure_target_quality,
    summarize_target_quality,
    target_correlation,
)


def rulings(
    blur=0.65, gain=1.0, modulation=1.0, angle=13.0, shift=0.0, shape=(128, 160)
):
    y, x = np.indices(shape)
    normal = x * np.cos(np.deg2rad(angle)) + y * np.sin(np.deg2rad(angle)) + shift
    phase = 2 * np.pi * normal / 20
    field = np.zeros(shape)
    for harmonic in range(1, 41, 2):
        field += (
            np.sin(harmonic * phase)
            * np.exp(-0.5 * (harmonic * 2 * np.pi * blur / 20) ** 2)
            / harmonic
        )
    # A square-wave transmission target, optically convolved with a Gaussian line spread.
    return gain * (0.43 + modulation * 0.31 * 4 / np.pi * field)


class TestOpticalQuality(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.i = 0

    def capture(self, image, *, fourcc="YYYY", bits=12, seed=1, noise=0.001):
        self.i += 1
        image = np.array(image, float)
        if fourcc != "YYYY":
            color = np.array(
                [{"R": 0.82, "G": 1.0, "B": 1.14}[k] for k in fourcc]
            ).reshape(2, 2)
            yy, xx = np.indices(image.shape)
            image *= color[yy % 2, xx % 2]
        data = np.rint(
            np.clip(
                image + np.random.default_rng(seed).normal(0, noise, image.shape), 0, 1
            )
            * ((1 << bits) - 1)
        ).astype(np.uint8 if bits == 8 else "<u2")
        filename = self.path / f"{self.i}.npy"
        np.save(filename, data, allow_pickle=False)
        meta = dict(
            valid_bits=bits,
            storage_bits=8 if bits == 8 else 16,
            byte_order="little",
            height=data.shape[0],
            width=data.shape[1],
            valid_bit_alignment="lsb",
            row_padding_bytes=0,
            sha256=hashlib.sha256(data.tobytes()).hexdigest(),
            stream_epoch="run-a",
            camera_id="dry-sensor-1",
            serial="121",
            frame_id=f"frame-{self.i}",
            fourcc=fourcc,
        )
        return filename, meta

    def observed(self, image, **options):
        result = measure_target_quality(*self.capture(image, **options))
        json.dumps(result, allow_nan=False)
        return result

    def test_edges_brightness_blur_and_contrast(self):
        sharp = self.observed(rulings())
        blurred = self.observed(rulings(blur=2.8))
        dim = self.observed(rulings(gain=0.55))
        weak = self.observed(rulings(modulation=0.45))
        for v in (sharp, blurred, dim, weak):
            self.assertTrue(v["accepted"], v.get("reason"))
            self.assertGreater(v["edge_count"], 5)
        self.assertLess(
            sharp["median_edge_width_px"], 0.62 * blurred["median_edge_width_px"]
        )
        self.assertGreater(sharp["score"], 1.7 * blurred["score"])
        self.assertAlmostEqual(
            sharp["score"], dim["score"], delta=0.05 * sharp["score"]
        )
        self.assertLess(weak["score"], 0.55 * sharp["score"])
        self.assertGreater(target_correlation(dim, sharp), 0.98)

    def test_native_phases_and_alignment(self):
        for fourcc in ("RGGB", "GRBG", "GBRG", "BGGR", "YYYY"):
            with self.subTest(fourcc=fourcc):
                sharp = self.observed(rulings(angle=51), fourcc=fourcc, bits=10)
                blur = self.observed(rulings(3, angle=51), fourcc=fourcc, bits=10)
                self.assertTrue(sharp["accepted"], sharp["reason"])
                self.assertTrue(blur["accepted"], blur["reason"])
                self.assertGreater(
                    sharp["score"] - sharp["uncertainty"],
                    blur["score"] + blur["uncertainty"],
                )
                blank = self.observed(np.full((128, 160), 0.40), fourcc=fourcc)
                self.assertFalse(blank["accepted"])

    def test_invalid_scenes(self):
        rng = np.random.default_rng(13)
        at = np.full((128, 160), 0.52)
        over = rulings(gain=2.4)
        hot = at.copy()
        hot[:, ::4] = 0.999
        noise = at + rng.normal(0, 0.13, at.shape)
        fine = rng.normal(size=at.shape)
        for _ in range(6):
            fine = (
                fine
                + np.roll(fine, 1, 0)
                + np.roll(fine, -1, 0)
                + np.roll(fine, 1, 1)
                + np.roll(fine, -1, 1)
            ) / 5.0
        smooth_noise = at + 0.08 * fine / fine.std()
        for f in (np.zeros_like(at), at, over, hot, noise, smooth_noise):
            v = self.observed(f)
            self.assertFalse(v["accepted"], (v["reason"], v["score"]))

    def test_repeats_and_changed_target(self):
        a = self.observed(rulings(), seed=6)
        b = self.observed(rulings(), seed=9)
        steady = summarize_target_quality([a, b])
        self.assertTrue(steady["accepted"], steady["reason"])
        self.assertGreater(steady["uncertainty"], 0)
        self.assertGreaterEqual(
            steady["uncertainty"], abs(steady["score"] - a["score"])
        )
        self.assertFalse(summarize_target_quality([a, a])["accepted"])
        self.assertFalse(summarize_target_quality([a])["accepted"])
        other = self.observed(rulings(shift=6))
        self.assertLess(target_correlation(a, other), 0.6)
        self.assertFalse(summarize_target_quality([a, other])["accepted"])
        self.assertEqual(
            target_correlation(
                a, dict(b, target_fingerprint=[0.0] * len(b["target_fingerprint"]))
            ),
            0,
        )
        self.assertEqual(target_correlation(a, dict(b, native_source={})), 0)
        reduced = self.observed(rulings(modulation=0.45))
        self.assertFalse(summarize_target_quality([a, reduced])["accepted"])

    def test_provenance_and_storage(self):
        for k in ("8", "16"):
            self.assertTrue(self.observed(rulings(), bits=int(k))["accepted"])
        path, meta = self.capture(rulings())
        with self.assertRaises(ValueError):
            measure_target_quality(path, dict(meta, sha256="0" * 64))
        with self.assertRaises(ValueError):
            measure_target_quality(path, dict(meta, width=meta["width"] + 2))
        with self.assertRaises(ValueError):
            measure_target_quality(path, dict(meta, fourcc="BGR8"))


if __name__ == "__main__":
    unittest.main()
