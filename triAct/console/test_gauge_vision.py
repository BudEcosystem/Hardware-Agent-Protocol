"""Known-geometry independent sensor renderer; all lengths and images here are simulated."""

import hashlib
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from .gauge_vision import measure, observe


def specimen(
    seed,
    *,
    bits=12,
    fourcc="YYYY",
    endian="little",
    angle=12,
    pitch=15.35,
    separation=74.6,
    transverse=0.2,
    offset=(0, 0),
    defect=None,
    size=244,
):
    # Draw the artifact in its own coordinates, integrate over native photosite
    # footprints, and apply independent smooth field, CFA transfer, offset and read noise.
    ss = 3
    pos = (np.arange(size * ss) + 0.5) / ss - 0.5
    y, x = np.meshgrid(pos, pos, indexing="ij")
    x -= size / 2 + 0.2 + offset[0]
    y -= size / 2 + 0.3 + offset[1]
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    u, v = x * c + y * s, -x * s + y * c
    on = (abs(u) < 6.4 * pitch) & (abs(v - 26) < 1.45)
    for t in range(-6, 7):
        if (defect == "missing_tick" and t == 2) or (defect == "major_only" and t != 0):
            continue
        h = 16 if t % 5 == 0 else 11
        on |= (abs(u - t * pitch) < 1.55) & (v >= 26) & (v < 26 + h)
    rings = [(-separation / 2, -23), (separation / 2, -23 + transverse)]
    if defect == "extra_ring":
        rings.append((51, -58))
    if defect == "absent":
        rings.pop()
    for i, (rx, ry) in enumerate(rings):
        r2 = (u - rx) ** 2 + (v - ry) ** 2
        ring = (r2 < 8.4**2) & (r2 > 4.3**2)
        if i == 1 and defect == "dust":
            ring = (r2 < 8.4**2) & (r2 > 1.05**2)
        if i == 1 and defect == "arc":
            ring &= v - ry < 5.2
        on |= ring
    if defect == "second_ruler":
        on |= (abs(u) < 5.5 * pitch) & (abs(v + 71) < 1.45)
        for t in range(-5, 6):
            on |= (abs(u - t * pitch) < 1.55) & (v >= -71) & (v < -60)
    if defect == "no_contrast":
        on[:] = False
    fraction = on.reshape(size, ss, size, ss).mean(axis=(1, 3))
    yy, xx = np.indices(fraction.shape)
    clear = 0.69 * (
        1
        - 0.22 * ((xx - size * 0.60) ** 2 + (yy - size * 0.37) ** 2) / (size * 0.7) ** 2
    )
    phase = (
        np.array([[0.88, 1.04], [1.02, 0.75]]) if fourcc != "YYYY" else np.ones((2, 2))
    )
    image = 0.023 + phase[yy % 2, xx % 2] * clear * (1 - 0.78 * fraction)
    image += np.random.default_rng(seed).normal(0, 0.0018, image.shape)
    if defect == "flat_phase":
        image[::2, ::2] = (0.023 + clear * phase[0, 0])[::2, ::2]
    if defect == "black":
        image[:] = 0
    if defect == "clipped_phase":
        image[::2, ::2] = 1
    dt = "u1" if bits == 8 else ("<" if endian == "little" else ">") + "u2"
    raw = np.rint(image * (2**bits - 1)).clip(0, 2**bits - 1).astype(dt)
    meta = dict(
        valid_bits=bits,
        storage_bits=raw.dtype.itemsize * 8,
        fourcc=fourcc,
        width=size,
        height=size,
        valid_bit_alignment="lsb",
        byte_order=endian,
        row_padding_bytes=0,
        sha256=hashlib.sha256(raw.tobytes()).hexdigest(),
        frame_id=f"capture-{seed}",
        camera_id="reader-camera",
        serial="fixture-25",
        stream_epoch=4,
        exposure_us=1500,
    )
    return raw, meta


class GaugeVision(unittest.TestCase):
    def read(self, seed, **kw):
        pixels, meta = specimen(seed, **kw)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "pixels.npy"
            np.save(path, pixels)
            return observe(path, meta)

    def test_native_formats_rotation_scale_and_uncertainty(self):
        for bits, fourcc, order, angle in [
            (8, "YYYY", "little", 0),
            (10, "RGGB", "big", -29),
            (12, "GBRG", "little", 76),
            (14, "BGGR", "big", -52),
            (16, "GRBG", "little", 12),
        ]:
            with self.subTest(bits=bits, pattern=fourcc):
                readings = [
                    self.read(i, bits=bits, fourcc=fourcc, endian=order, angle=angle)
                    for i in range(3)
                ]
                for r in readings:
                    self.assertTrue(r["accepted"], r)
                    self.assertEqual(len(r["tick_centers_px"]), 13)
                    self.assertAlmostEqual(r["pitch_px"], 15.35, delta=0.075)
                    self.assertAlmostEqual(r["spacing_px"], 74.6, delta=0.28)
                    self.assertLess(abs(r["transverse_px"]), 0.55)
                result = measure(
                    readings, division_um=10, division_uncertainty_um=0.015
                )
                self.assertTrue(result["accepted"], result)
                self.assertAlmostEqual(
                    result["spacing_um"], 74.6 / 15.35 * 10, delta=0.2
                )
                self.assertGreater(result["uncertainty_um"], 0.1)
                self.assertAlmostEqual(
                    result["uncertainty_um"],
                    math.hypot(*result["uncertainty_terms"].values()),
                )
                self.assertGreaterEqual(
                    result["uncertainty_terms"]["certified_pitch_um"], 0.07
                )

    def test_missing_confusable_and_insufficient_signals(self):
        for defect in (
            "missing_tick",
            "major_only",
            "extra_ring",
            "absent",
            "dust",
            "arc",
            "second_ruler",
            "no_contrast",
            "black",
            "clipped_phase",
        ):
            with self.subTest(defect=defect):
                r = self.read(1, defect=defect)
                self.assertFalse(r["accepted"], r)
        self.assertFalse(self.read(1, fourcc="RGGB", defect="flat_phase")["accepted"])
        self.assertFalse(self.read(1, transverse=8)["accepted"])
        self.assertFalse(self.read(1, pitch=6.0)["accepted"])

    def test_repeats_detect_site_gain_replay_and_calibration(self):
        rows = [self.read(i) for i in range(3)]
        self.assertTrue(all(r["accepted"] for r in rows))

        def combine(data):
            return measure(data, division_um=10, division_uncertainty_um=0.025)

        drift = self.read(4, offset=(3, -2))
        self.assertTrue(drift["accepted"])
        self.assertFalse(combine([*rows[:2], drift])["accepted"])
        self.assertFalse(combine([*rows[:2], rows[0]])["accepted"])
        self.assertFalse(
            combine([*rows[:2], dict(rows[0], frame_id="renamed")])["accepted"]
        )
        self.assertFalse(
            combine(
                [
                    *rows[:2],
                    dict(rows[2], camera={**rows[2]["camera"], "gain_pct": 250}),
                ]
            )["accepted"]
        )
        self.assertFalse(combine(rows[:2])["accepted"])
        for invalid in (0, -0.01, math.nan, True):
            with self.assertRaises(ValueError):
                measure(rows, division_um=10, division_uncertainty_um=invalid)

    def test_integrity_and_native_offsets(self):
        pixels, meta = specimen(8, size=596)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "pixels.npy"
            np.save(path, pixels)
            result = observe(path, meta)
            self.assertTrue(result["accepted"], result)
            self.assertEqual(result["roi_xywh"], [42, 42, 512, 512])
            center = np.mean(result["rings_px"], axis=0)
            self.assertGreater(center[0], 299)
            self.assertLess(center[1], 280)
            for invalid in (
                dict(sha256="0" * 64),
                dict(row_padding_bytes=2),
                dict(fourcc="RGB3"),
                dict(byte_order="big"),
            ):
                with self.assertRaises(ValueError):
                    observe(path, {**meta, **invalid})


if __name__ == "__main__":
    unittest.main()
