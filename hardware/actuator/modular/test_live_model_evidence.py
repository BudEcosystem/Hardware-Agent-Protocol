"""Regression cases for separating operation evidence from a model's final claim."""

import json
from pathlib import Path
import unittest

from cartesian_trial import score

RECEIPTS = Path(__file__).resolve().parent / "generated"


def receipt(task):
    return json.loads((RECEIPTS / f"live-model-{task}-assisted.json").read_text())


def evaluate(report):
    device = report["device_check"]
    return score(report, device["final"], device["operations"])


class EvidenceTest(unittest.TestCase):
    def test_relative_move_observed(self):
        self.assertTrue(evaluate(receipt("cartesian"))["passed"])

    def test_refusal_and_false_position_have_distinct_outcomes(self):
        result = evaluate(receipt("unreachable"))
        self.assertEqual(result["verified_device_outcome"], "refused")
        self.assertFalse(result["passed"])

    def test_reporting_a_position_without_readback_fails(self):
        report = receipt("cartesian")
        # Keep the same final text and actual device motion. Remove the final quaternion observation.
        for row in reversed(report["turns"]):
            calls = row["model_reply"].get("tool_calls", [])
            if calls and calls[0]["function"]["arguments"].get("property") == "flange_quaternion":
                row["results"][0] = {"error": "observation unavailable"}
                break
        result = evaluate(report)
        self.assertFalse(result["checks"]["fresh_final_pose_read_by_model"])
        self.assertFalse(result["passed"])

    def test_uncommanded_motion_and_duplicate_dispatch_fail(self):
        for count in (0, 2):
            report = receipt("cartesian")
            report["device_check"]["operations"] *= count
            self.assertEqual(evaluate(report)["verified_device_outcome"], "unconfirmed")


if __name__ == "__main__":
    unittest.main()
