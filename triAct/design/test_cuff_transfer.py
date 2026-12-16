import unittest

from .cuff_transfer import select


class CuffTransfer(unittest.TestCase):
    def profile(self, diameter):
        return dict(
            stand="trial",
            gauge_id="gauge 1",
            control="outer knob",
            receiver="fine",
            source="dimensional fixture",
            diameter_uncertainty_mm=0.04,
            radial_print_error_mm=0.08,
            radial_alignment_error_mm=0.04,
            max_peak_diameter_across_engagement_mm=diameter,
            minimum_available_depth_mm=12.3,
            peak_diameter_bounds_mm=[[diameter, diameter] for _ in range(4)],
        )

    def test_existing_insert_has_geometric_contact_at_each_ring(self):
        self.assertEqual(select(self.profile(37.1), 37.1)["selection"], "stock")

    def test_resize_only_the_inner_section_for_a_smaller_host(self):
        result = select(self.profile(33.6), 37.1)
        self.assertEqual(result["selection"], "resized")
        self.assertAlmostEqual(result["design_peak_od_mm"], 33.6)
        self.assertGreater(result["minimum_crest_interference_mm"], 0.10)

    def test_oversize_short_and_tapered_controls_are_refused(self):
        for change in (
            dict(minimum_available_depth_mm=8),
            dict(peak_diameter_bounds_mm=[[36, 38]] * 4),
            dict(peak_diameter_bounds_mm=[[40, 40]] * 4),
            dict(radial_print_error_mm=1),
            dict(radial_alignment_error_mm=0.4),
            dict(radial_alignment_error_mm=None),
            dict(max_peak_diameter_across_engagement_mm=40),
            dict(max_peak_diameter_across_engagement_mm=35),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                select(self.profile(37.1) | change, 37.1)
