"""Dry 10× glass inspection fixture. This module is imported by the harness, never the agent.

The optical axis stays fixed in the microscope frame. A carriage movement (x,y) mm
centres specimen point (−x,−y) under the lens. Image right is specimen +X and image
down is specimen −Y. The useful object-space field is 1.024 × 1.024 mm. Mechanical
coordinates and defect truth are fixture-side only; the camera endpoint receives RGGB
words from the ordinary frame_source callback.
"""

import hashlib
from functools import lru_cache
import math
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import cv2
import numpy as np

from .micrometer_vision import focus_score
from .spot_vision import features, texture_shift
from .test_stage_recovery import MarkedSlide


class MetricInspectionSlide(MarkedSlide):
    """A lightly stippled inspection coating with localized deposits on 75 × 25 mm glass."""

    size = 512
    # Illustrative relay and software reduction on a 3.2 µm physical pixel pitch.
    # An actual instrument must measure this combination with a stage micrometer.
    native_pitch_mm = 0.0032 / (10 * 0.32)
    pitch_mm = native_pitch_mm * 2
    stops = ((-1.2, 0.0), (0.0, 0.9), (1.2, 0.0))  # Requested carriage coordinates, mm.
    focus_um_per_pulse = 4.0
    na = 0.25

    def __init__(self, rack, *, seed=1874, order=("weak", "strong", "clean")):
        if sorted(order) != ["clean", "strong", "weak"]:
            raise ValueError(
                "Assign weak, strong and clean exactly once to the three fields."
            )
        self.rack = rack
        self.seed = seed
        self.exposures = {}
        rng = np.random.default_rng(seed)
        # Non-periodic coating texture on the 18 × 14 mm inspection area. Two
        # independent spatial frequencies and amplitudes stay below defect threshold.
        self._texture = []
        for spacing, gain in ((0.006, 65.0), (0.038, 78.0)):
            dims = (math.ceil(14 / spacing) + 5, math.ceil(18 / spacing) + 5)
            grain = rng.integers(0, 256, dims, dtype=np.uint8)
            self._texture.append((grain, spacing, gain))
        self._deposits = []
        for (sx, sy), kind in zip(self.stops, order):
            centers = {
                "weak": [(-0.030, 0.014)],
                "strong": [(-0.047, 0.014), (0.062, -0.034)],
                "clean": [],
            }[kind]
            for j, (dx, dy) in enumerate(centers):
                center = np.array([-sx + dx, -sy + dy]) + rng.uniform(-0.012, 0.012, 2)
                radius = (
                    (0.0125, 0.0105)
                    if kind == "weak"
                    else ((0.017, 0.012), (0.011, 0.014))[j]
                )
                loss = 1210 if kind == "weak" else (2420, 1920)[j]
                self._deposits.append((center, radius, rng.uniform(0, np.pi), loss))
        # Supersample the finite photosite aperture. The outer guard band lets the
        # defocused optical PSF receive light from beyond the crop.
        self._ss = 2
        self._pad = 28
        side = (self.size + 2 * self._pad) * self._ss
        u = (np.arange(side, dtype=np.float32) + 0.5 - side / 2) * (
            self.pitch_mm / self._ss
        )
        self._u, self._v = np.meshgrid(u, -u)
        y, x = np.indices((self.size, self.size), dtype=np.float32)
        self._irradiance = 1 - 0.035 * (
            (x + 0.5 - self.size / 2) ** 2 + (y + 0.5 - self.size / 2) ** 2
        ) / (self.size**2 / 2)
        # The flushed and accepted exposures share optics at a stationary pose.
        # Only irradiance is reusable. Each acquired frame samples its own noise.
        self._stationary_light = lru_cache(maxsize=1)(self._project)
        # One dry substrate and carriage pose serve an entire through-focus stack.
        # Only the field raster is reusable. Focus PSF and read noise are separate.
        self._stationary_coating = lru_cache(maxsize=1)(self._coating)

    def _coating(self, xy):
        x = self._u - xy[0]
        y = self._v - xy[1]
        plate = np.full(x.shape, 3000.0, np.float32)
        active = (np.abs(x) <= 9) & (np.abs(y) <= 7)
        for grain, spacing, gain in self._texture:
            samples = cv2.remap(
                grain,
                (x + 9) / spacing + 2,
                (y + 7) / spacing + 2,
                cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REPLICATE,
            )
            plate += np.where(
                active, (samples.astype(np.float32) - 127.5) * (gain / 74), 0
            )
        for center, (a, b), angle, loss in self._deposits:
            if abs(center[0] + xy[0]) > 0.65 or abs(center[1] + xy[1]) > 0.65:
                continue
            dx, dy = x - center[0], y - center[1]
            ct, st = np.cos(angle), np.sin(angle)
            footprint = ((dx * ct + dy * st) / a) ** 2 + (
                (dy * ct - dx * st) / b
            ) ** 2 <= 1
            plate[footprint] -= loss
        return plate

    def _project(self, xy, focus_pulses):
        plate = self._stationary_coating(xy)
        # Weak tilt of the deposited top plane. The diffraction-limited core uses
        # 550 nm light; the defocus disc's equal-second-moment Gaussian has sigma R/2.
        plane_um = 160 + 0.65 * (-xy[0]) - 0.42 * (-xy[1])
        error_um = focus_pulses * self.focus_um_per_pulse - plane_um
        blur_um = math.hypot(
            0.21 * 0.55 / self.na,
            abs(error_um) * math.tan(math.asin(self.na)) / 2,
            1000 * self.native_pitch_mm / math.sqrt(12),
        )
        blur_px = blur_um / (1000 * self.pitch_mm / self._ss)
        plate = cv2.GaussianBlur(plate, (0, 0), blur_px)
        trim = self._pad * self._ss
        # Sample the central 1024² virtual crop, then combine four *same-colour*
        # native photosites per output word. Each original 4×4 Bayer block
        # yields one complete output 2×2 RGGB cell, without demosaicing.
        unbinned = plate[trim:-trim, trim:-trim]
        cells = unbinned.reshape(self.size // 2, 4, self.size // 2, 4)
        photons = np.empty((self.size, self.size), dtype=np.float32)
        for cy in range(2):
            for cx in range(2):
                photons[cy::2, cx::2] = cells[:, cy::2, :, cx::2].mean(axis=(1, 3))
        photons *= self._irradiance
        photons[0::2, 0::2] *= (
            1.016  # RGGB flat-field response under white transmitted light.
        )
        photons[1::2, 1::2] *= 0.974
        return photons

    def frame(self, sequence, xy, focus_pulses):
        """Render one exposure. The analytical pose stays inside the fixture."""
        photons = self._stationary_light(tuple(xy), focus_pulses)
        rng = np.random.default_rng(np.random.SeedSequence([self.seed, sequence]))
        signal = photons + rng.normal(
            0, np.sqrt(2.4**2 + photons.clip(0) / 40.0), photons.shape
        )
        return np.rint(signal).clip(0, 4095).astype("<u2")

    def __call__(self, sequence):
        if hasattr(self, "physical_xy"):
            xy = self.physical_xy()  # Installed independent camera/rotor scene observes the same downstream knob.
        else:
            px, py = (
                self.positions()
            )  # First signed int64 from each native plant is *downstream* position.
            xy = (px * 0.05, py * -0.0625)
        focus = int.from_bytes(
            os.pread(self.rack.plants[1].fileno(), 8, 0), "little", signed=True
        )
        payload = self.frame(sequence, xy, focus).tobytes()
        self.exposures[hashlib.sha256(payload).hexdigest()] = dict(
            sequence=sequence, carriage_mm=list(xy), focus_knob_pulses=focus
        )
        return payload


class MetricInspectionOptics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slide = MetricInspectionSlide(None)
        cls.region = dict(valid_bits=12, box_xywh=[0, 0, 512, 512])

    def candidates(self, slide, seq, xy, focus):
        return features(slide.frame(seq, xy, focus), self.region, 0.12)

    def test_coating_cache_preserves_raw_words_on_focus_change_and_xy_revisit(self):
        cached = MetricInspectionSlide(None, order=("clean", "weak", "strong"))
        fresh = MetricInspectionSlide(None, order=("clean", "weak", "strong"))
        fresh._stationary_coating = fresh._coating
        poses = [
            ((-1.16, 0.013), 40),
            ((-1.16, 0.013), 30),
            ((1.129, -0.019), 40),
            ((-1.16, 0.013), 40),
        ]
        for sequence, (position, focus) in enumerate(poses):
            np.testing.assert_array_equal(
                cached.frame(sequence, position, focus),
                fresh.frame(sequence, position, focus),
            )
        self.assertEqual(cached._stationary_coating.cache_info().hits, 1)

    def test_distinct_dry_fields_finite_sampling_and_shuffled_article(self):
        a = self.slide
        for s, counts, best in (
            (a, [1, 2, 0], 1),
            (
                MetricInspectionSlide(
                    None, seed=317, order=("clean", "weak", "strong")
                ),
                [0, 1, 2],
                2,
            ),
        ):
            rows = [
                self.candidates(s, i, p, 40)["spots"] for i, p in enumerate(s.stops)
            ]
            self.assertEqual([len(row) for row in rows], counts)
            peaks = [max((v["peak_drop"] for v in row), default=0) for row in rows]
            self.assertEqual(int(np.argmax(peaks)), best)
            for i, p in enumerate(s.stops):
                observed = np.asarray([v["xy"] for v in rows[i]])
                for center, _, _, _ in s._deposits:
                    pixel = (center + np.asarray(p)) * np.array(
                        [1, -1]
                    ) / s.pitch_mm + (s.size - 1) / 2
                    if all((pixel > 0) & (pixel < s.size - 1)):
                        self.assertLess(
                            np.linalg.norm(observed - pixel, axis=1).min(), 2
                        )

    def test_nonperiodic_substrate_independently_tracks_oriented_stage_revisit(self):
        s = self.slide
        a = self.candidates(s, 100, s.stops[1], 40)
        shifted = (s.stops[1][0] + 0.028, s.stops[1][1] - 0.020)
        b = self.candidates(s, 101, shifted, 40)
        c = self.candidates(s, 102, s.stops[1], 40)
        np.testing.assert_allclose(
            texture_shift(a, b)["shift_xy_px"], [14, 10], atol=0.35
        )  # The public texture report expresses shifts in output photosites.
        np.testing.assert_allclose(
            texture_shift(a, c)["shift_xy_px"], [0, 0], atol=0.25
        )

    def test_true_focus_peak_and_raw_bayer_response(self):
        s = self.slide
        for p in s.stops:
            scores = []
            for i, f in enumerate((20, 30, 40, 50, 60)):
                a = s.frame(304 + i, p, f)
                b = a.astype(float).reshape(256, 2, 256, 2).mean(axis=(1, 3))
                self.assertGreater(np.diff(np.percentile(b, [2, 98]))[0] / 4095, 0.035)
                scores.append(focus_score(b))
            self.assertGreater(scores[2], 1.1 * max(scores[:2] + scores[3:]))
        image = s.frame(999, s.stops[2], 40)
        means = [image[y::2, x::2].mean() for y, x in ((0, 0), (0, 1), (1, 0), (1, 1))]
        self.assertGreater(means[0], max(means[1:3]))
        self.assertLess(means[3], min(means[1:3]))
        self.assertEqual(image.dtype, np.dtype("<u2"))
        self.assertLessEqual(image.max(), 4095)

    def test_callback_reads_downstream_knob_after_clutch_and_never_command_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {i: open(Path(tmp) / str(i), "w+b") for i in (1, 3, 4)}
            try:
                for i, v in ((1, 40), (3, -24), (4, 0)):
                    # The plant state independently exposes downstream, spindle and command.
                    files[i].write(np.array([v, 970, 980, 990], dtype="<i8").tobytes())
                    files[i].flush()
                s = MetricInspectionSlide(SimpleNamespace(plants=files))
                payload = s(31)
                np.testing.assert_array_equal(
                    np.frombuffer(payload, dtype="<u2").reshape(512, 512),
                    s.frame(31, s.stops[0], 40),
                )
                self.assertEqual(len(s.exposures), 1)
            finally:
                for f in files.values():
                    f.close()
