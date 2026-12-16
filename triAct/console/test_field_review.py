"""Independent padded image/feature controls for matching dry inspection fields."""

import unittest

import cv2
import numpy as np

from .field_review import registration, validate_request
from .spot_vision import FieldQuality, features, mark_hypotheses


class ReviewControls(unittest.TestCase):
    def test_relocated_substrate_and_camera_fixed_mark_are_distinguished(self):
        grain = np.random.default_rng(433).normal(0, 180, (650, 700)).astype(np.float32)
        grain = cv2.GaussianBlur(grain, (0, 0), 1.2) * 3 + 2800
        cv2.circle(grain, (260, 300), 9, 650, -1)
        samples = []
        for x in (25, 71):
            view = grain[100:612, x : x + 512].copy()
            cv2.circle(view, (90, 115), 8, 500, -1)
            samples.append(
                features(
                    view.astype(np.uint16),
                    dict(box_xywh=[0, 0, 512, 512], valid_bits=12),
                    0.12,
                )
            )
        a, b = samples
        move = registration(a, b)
        np.testing.assert_allclose(move["shift_xy_px"], [-46, 0], atol=1)
        behavior = {
            tuple(mark["xy"]): mark_hypotheses(mark, a["spots"], b, move["shift_xy_px"])
            for mark in a["spots"]
        }
        self.assertEqual(
            [list(v) for _, v in sorted(behavior.items())],
            [["image_fixed"], ["moves_with_glass"]],
        )
        impostor = features(
            np.roll(grain, 340, axis=0)[:512, :512].astype(np.uint16),
            dict(box_xywh=[0, 0, 512, 512], valid_bits=12),
            0.12,
        )
        # Independent texture with no true two-dimensional overlap.
        impostor["cells"] = (
            np.random.default_rng(44)
            .uniform(0.3, 0.6, b["cells"].shape)
            .astype("float32")
        )
        with self.assertRaises(FieldQuality):
            registration(a, impostor)

    def test_periodic_or_blank_field_has_no_unique_revisit(self):
        tiles = np.indices((256, 256)).sum(axis=0) % 8
        for cells in (
            tiles.astype("float32") * 0.015,
            np.full((256, 256), 0.5, dtype="float32"),
        ):
            field = dict(cells=cells, excluded=[])
            with self.assertRaises(FieldQuality):
                registration(field, field)

    def test_request_identity_and_roi_bounds(self):
        default = dict(frame_keys=["a", "b"], minimum_drop=0.12)
        validate_request(default)
        for bad in (
            dict(frame_keys=["a", "a"]),
            dict(box=[0, 0, 10, 10]),
            dict(minimum_drop=True),
            dict(minimum_drop=float("nan")),
            dict(reference_key=""),
        ):
            with self.assertRaises(ValueError):
                validate_request({**default, **bad})


if __name__ == "__main__":
    unittest.main()
