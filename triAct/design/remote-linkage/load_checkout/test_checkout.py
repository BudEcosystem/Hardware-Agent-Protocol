"""Finite-difference linkage work and archival evidence from the native test."""

import hashlib
import json
from pathlib import Path
import unittest

import numpy as np

import checkout


class LinkageCheckout(unittest.TestCase):
    def test_derivatives_and_directional_work(self):
        for axis, control in checkout.CONTROLS.items():
            bounds = checkout.SETTINGS.windows[control]
            for p in range(bounds[0] + 1, bounds[1]):
                angle = checkout.SETTINGS.angle(control, p)
                d = 0.00005
                if axis == 7:
                    tip_displacement = checkout.RADIUS * abs(
                        np.radians(
                            checkout.iris.lever_angle_deg(angle + d)
                            - checkout.iris.lever_angle_deg(angle - d)
                        )
                    )
                else:
                    from triAct.design import beam_geometry

                    tip_displacement = beam_geometry.selector_travel_mm(
                        angle + d
                    ) - beam_geometry.selector_travel_mm(angle - d)
                self.assertAlmostEqual(
                    checkout.leverage(axis, p),
                    tip_displacement / np.radians(2 * d),
                    places=6,
                )
            weak = checkout.profile(axis)
            self.assertIsNone(checkout.expected_obstruction(axis, weak, *bounds))
            self.assertIsNone(
                checkout.expected_obstruction(axis, weak, *reversed(bounds))
            )
            result = checkout.expected_obstruction(
                axis, checkout.profile(axis, strong=True), *reversed(bounds)
            )
            self.assertEqual(
                (result["failure"], result["knob_pulses"]),
                ("stall", 58 if axis == 7 else 30),
            )
        mismatch = checkout.expected_obstruction(
            7, checkout.profile(7, True, True), 70, -23
        )
        self.assertEqual((mismatch["failure"], mismatch["knob_pulses"]), ("slip", 63))
        self.assertEqual(checkout.backlash_profile()[0].upstream_backlash_pulses, 5)
        self.assertEqual(checkout.backlash_profile()[0].downstream_backlash_pulses, 1)

    def test_published_source_pixels_and_mechanical_receipts(self):
        folder = Path(__file__).resolve().parent / "review"
        records = json.loads((folder / "checkout.json").read_text())
        archive = folder / "frames.npz"
        self.assertEqual(
            hashlib.sha256(archive.read_bytes()).hexdigest(),
            records["source_frame_archive_sha256"],
        )
        with np.load(archive, allow_pickle=False) as arrays:
            keys = set()
            for scenario in records["cases"].values():
                for f in scenario["frames"].values():
                    pixels = arrays[f["array_key"]]
                    keys.add(f["array_key"])
                    self.assertEqual(
                        f["sha256"], hashlib.sha256(pixels.tobytes()).hexdigest()
                    )
                    self.assertEqual(f["median_counts"], float(np.median(pixels)))
                if failed := scenario.get("return_challenge"):
                    self.assertEqual(
                        failed["source_frames_after_failed_request"],
                        failed["source_frames_before_failed_request"],
                    )
                    self.assertEqual(failed["qualified_new_exposures"], 0)
                    self.assertEqual(
                        failed["forecast"]["knob_pulses"],
                        failed["at_stop"]["plant"]["knob_pulses"],
                    )
                    self.assertEqual(failed["at_stop"]["vm_mv"], 0)
                    self.assertFalse(failed["at_stop"]["permit"])
            self.assertEqual(set(arrays), keys)
        loop = records["geometric_play"]["independent_bounded_round_trip"]
        self.assertEqual(
            [r["at_stop"]["plant"]["knob_pulses"] for r in loop], [38, 2, 38]
        )
        self.assertTrue(
            all(r["residual_to_requested_detent_mm"] > checkout.SEAT_MM for r in loop)
        )
        self.assertTrue(
            all(
                r["new_source_frames"] == 0 and r["distal_observed_seat"] is None
                for r in loop
            )
        )


if __name__ == "__main__":
    unittest.main()
