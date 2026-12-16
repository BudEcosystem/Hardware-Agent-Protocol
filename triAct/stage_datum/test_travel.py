import copy
import unittest
from .travel import (
    AXES,
    IDS,
    fixture_receipt,
    load_receipt,
    step_envelope,
    qualify,
    receipt_digest,
    sha,
    canonical,
)


class MotionBounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ids = {
            k: (
                sha(k.encode())
                if k.endswith(("digest", "sha256")) or k == "stage_calibration_id"
                else k
            )
            for k in IDS
        }
        cls.r = fixture_receipt(cls.ids)

    def test_verified(self):
        got = load_receipt(
            self.r,
            source="fixture",
            identities=self.ids,
            expected_sha256=receipt_digest(self.r),
        )
        self.assertEqual(got["qualified_cases"], 216)
        for axis in AXES:
            for d in (-1, 1):
                e = step_envelope(got, axis, d)
                self.assertLess(e["final_min_along_mm"], 0)
                self.assertGreater(e["final_max_along_mm"], 0.05)
                self.assertGreater(e["final_max_cross_mm"], e["max_cross_mm"])
        self.assertEqual(got["motor_sign"]["y"], -1)
        for bad in (0, 9, True, 1.4):
            with self.assertRaises(ValueError):
                step_envelope(got, "x", 1, bad)

    def test_false_source_or_identity(self):
        for ids, source, key in [
            ({**self.ids, "AX03_boot": "different"}, "fixture", receipt_digest(self.r)),
            (self.ids, "hardware", receipt_digest(self.r)),
            (self.ids, "fixture", "0" * 64),
        ]:
            with self.assertRaises(ValueError):
                load_receipt(self.r, identities=ids, source=source, expected_sha256=key)

    def test_heldout(self):
        reg = self.r["registration"]
        records = self.r["records"]
        with self.assertRaises(ValueError):
            qualify(reg, records[:-1])
        with self.assertRaises(ValueError):
            qualify(reg, records + [records[0]])
        for sample, delta in [(1, 0.04), (2, 0.4), (-1, 0.05)]:
            shifted = copy.deepcopy(records[0])
            shifted["trace"]["samples"][sample]["xy"][0] += delta
            shifted["raw_sha256"] = sha(canonical(shifted["trace"]))
            with self.assertRaises(ValueError):
                qualify(reg, [shifted, *records[1:]])

    def test_retained_derived_fields(self):
        changed = {**self.r, "max_coast_mm": 0.9}
        with self.assertRaises(ValueError):
            load_receipt(
                changed,
                identities=self.ids,
                source="fixture",
                expected_sha256=receipt_digest(changed),
            )
