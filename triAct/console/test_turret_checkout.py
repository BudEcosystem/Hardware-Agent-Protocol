"""Normal rack entry points under characterized play, optical misses and interruption."""

from pathlib import Path
import tempfile
import unittest

from .drive_checkout import CAM, profiles
from .turret_seek import journey_receipt
from .turret_checkout import (
    cancellation,
    fault,
    final_cancellation,
    revised_profile,
    tour,
    wrong_hint,
)


class NativeTurretCheckout(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tu-regress-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profiles = profiles(CAM)

    async def test_directional_revisits_are_reconfirmed_and_the_camera_remains_fenced(
        self,
    ):
        result = await tour(
            self.root, self.profiles["mechanical_play"], capture_gate=True
        )
        self.assertEqual(
            [row["public_endpoint"]["absolute_pulses"] for row in result["tours"]],
            [-332, 333, -9, -332, 333, -9],
        )
        self.assertEqual(
            [row["released_stops"] for row in result["tours"][3:]], [2, 4, 2]
        )
        self.assertFalse(
            result["exposure_checks"]["intermediate_station"]["reported_settled"]
        )
        self.assertEqual(len(result["settled_captures"]), 6)

    async def test_wrong_in_band_learned_hint_is_not_an_optical_confirmation(self):
        result = await wrong_hint(self.root, self.profiles["mechanical_play"])
        seat = result["recovered"]
        self.assertEqual(seat["public_endpoint"]["absolute_pulses"], -332)
        self.assertEqual(seat["seat_witness"]["objective"], 4)
        self.assertLessEqual(seat["released_stops"], 85)

    async def test_stall_and_downstream_slip_use_different_witnesses(self):
        stall = await fault(self.root / "stall", self.profiles["stalled"], "stall")
        slip = await fault(self.root / "slip", self.profiles["slipped"], "slip")
        self.assertEqual(
            (stall["measured_pod_fault"], slip["measured_pod_fault"]), (5, 0)
        )
        self.assertEqual(slip["independent_plant"]["knob_pulses"], 0)
        self.assertEqual(slip["independent_plant"]["spindle_pulses"], 304)

    async def test_cancel_during_transfer_and_final_observation(self):
        partial = await cancellation(
            self.root / "in-flight", self.profiles["mechanical_play"]
        )
        self.assertEqual(partial["measured_motor_rail_mv"], 0)
        for during in (False, True):
            with self.subTest(during_final_read=during):
                row = await final_cancellation(
                    self.root / f"final-{during}",
                    self.profiles["cup_play_only"],
                    during_fresh_read=during,
                )
                self.assertEqual(row["learned"], {})
                self.assertTrue(row["physical_seat"]["seated"])

    def test_journey_reversal_retains_child_identity_polarity_and_effect(self):
        initial = {"absolute_pulses": 100, "encoder_edges": 27, "encoder_sign": -1}
        moves = [
            dict(
                id=ident,
                device="triact-ax05",
                pod_axis="AX05",
                action="move_relative",
                arguments={"pulses": d},
                effect=effect,
                result={
                    "absolute_pulses": p,
                    "encoder_edges": e,
                    "delta_edges": de,
                    "motor_permit": False,
                },
            )
            for ident, d, p, e, de, effect in (
                ("op-A", -7, 93, 29, -2, "unverified"),
                ("op-B", 4, 97, 28, 1, "verified"),
            )
        ]
        path = [{"stops": [{"operation_id": c["id"]} for c in moves]}]
        receipt = journey_receipt(
            "request", initial, moves, path, {"after": {"source": "hardware-usb"}}
        )
        self.assertEqual(receipt["effect"], "unverified")
        self.assertEqual(receipt["result"]["gross_commanded_pulses"], 11)
        self.assertEqual(receipt["arguments"]["pulses"], -3)
        self.assertEqual(receipt["result"]["delta_edges"], -1)
        self.assertEqual(receipt["result"]["raw_delta_edges"], 1)
        self.assertEqual(receipt["last_move"]["result"]["delta_edges"], 1)
        self.assertEqual(receipt["last_move"]["id"], "op-B")
        with self.assertRaises(RuntimeError):
            journey_receipt(
                "request", {**initial, "encoder_edges": 99}, moves, path, {"after": {}}
            )

    def test_revised_planning_bound_excludes_the_unclamped_encoder_sleeve(self):
        load, geometry = revised_profile(self.profiles["seated"])
        self.assertEqual(
            (load.upstream_backlash_pulses, load.downstream_backlash_pulses), (8, 2)
        )
        self.assertAlmostEqual(
            geometry["unclamped_encoder_sleeve_separate_deg"], 2.1106, places=3
        )
