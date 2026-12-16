"""Optical feedback, reversed lamp spindles and clipped Bayer channels."""

import hashlib
from pathlib import Path
import tempfile
import unittest

import numpy as np

from .illumination import (
    dial_fraction,
    meter,
    next_position,
    qualified_positions,
    target_range,
)


class FieldIllumination(unittest.TestCase):
    def test_meter_uses_native_color_phases_and_checks_original_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "image.npy"
            data = np.full((40, 48), 400, dtype=">u2")
            data[::2, ::2] = 4095
            np.save(path, data)
            meta = dict(
                width=48,
                height=40,
                valid_bits=12,
                storage_bits=16,
                byte_order="big",
                valid_bit_alignment="lsb",
                row_padding_bytes=0,
                fourcc="RGGB",
                sha256=hashlib.sha256(data.tobytes()).hexdigest(),
            )
            evidence = meter(path, meta)
            self.assertAlmostEqual(
                evidence["median_fraction"], (4095 + 3 * 400) / (4 * 4095)
            )
            self.assertEqual(evidence["peak_channel_clip"], 1)
            self.assertEqual(evidence["raw_roi_xywh"], [0, 0, 48, 40])
            meta["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                meter(path, meta)

    def test_reversed_spindle_interpolates_between_marks(self):
        levels = {0: 60, 50: 20, 100: -20}
        state = dict(absolute_pulses=20, lower=-20, upper=60, max_move=100)

        def obs(p, v, clip=0):
            return dict(
                spindle=dict(absolute_pulses=p),
                median_fraction=v,
                peak_channel_clip=clip,
            )

        self.assertEqual(
            next_position(levels, state, [obs(20, 0.3), obs(-20, 0.7)], 0.5, 0.02),
            (0, None),
        )
        self.assertEqual(dial_fraction(levels, 0), 75)
        state["max_move"] = 6
        self.assertEqual(next_position(levels, state, [obs(20, 0.3)], 0.5, 0.02)[0], 14)
        self.assertIn(
            "darker",
            next_position(levels, state, [obs(20, 0.3), obs(-10, 0.2)], 0.5, 0.02)[1],
        )
        self.assertIn(
            "clipping", next_position(levels, state, [obs(20, 0.3, 0.2)], 0.5, 0.02)[1]
        )
        self.assertIn(
            "No motor pulse",
            next_position(levels, state, [obs(-20, 0.3)], 0.5, 0.02)[1],
        )

    def test_qualification_uses_both_witnessed_ends_and_one_direction(self):
        axes = {f"AX{i:02}": {} for i in range(1, 10)}
        cfg = dict(qualification_id="LED", settle_ms=20, min_pct=15, max_pct=95)
        axes["AX06"]["settings"] = {"15": 10, "50": 0, "95": -20}
        self.assertEqual(list(qualified_positions(cfg, axes).values()), [10, 0, -20])
        axes["AX06"]["settings"]["50"] = 15
        with self.assertRaisesRegex(ValueError, "direction"):
            qualified_positions(cfg, axes)
        cfg["min_pct"] = 0
        with self.assertRaisesRegex(ValueError, "both ends"):
            qualified_positions(cfg, axes)
        for target, tolerance in [
            (True, 0.1),
            (0.9, 0.2),
            (float("nan"), 0.1),
            (0.5, 0),
        ]:
            with self.assertRaises(ValueError):
                target_range(target, tolerance)
