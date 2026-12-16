import json
import tempfile
from pathlib import Path
import unittest
from checkout import Bench, PROFILE, trial
from lifecycle import set_lamp_power


class LampOperations(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as t:
            rows = trial(Path(t))["cases"]
            self.assertEqual(rows["switch_on"]["receipt"]["rocker_state"], "on")
            self.assertEqual(rows["switch_off"]["receipt"]["emission_state"], "dark")
            self.assertEqual(rows["rail_stuck"]["receipt"]["motor_power"], "energized")
            self.assertEqual(rows["stranded"]["receipt"]["parked"], False)

    def test_no_move_after_rebooted_journal_or_owner_collision(self):
        with tempfile.TemporaryDirectory() as t:
            b = Bench(Path(t))
            journal_key = json.dumps(
                [
                    PROFILE.mount,
                    PROFILE.controller,
                    PROFILE.camera,
                    PROFILE.optics,
                    "p",
                ],
                separators=(",", ":"),
            )
            b.journal.reserve(journal_key, "on")
            b.journal.phase(journal_key, "actuation_pending")
            r = set_lamp_power("on", key="p", io=b, profile=PROFILE)
            self.assertEqual(r["status"], "refused")
            b.occupied = True
            r = set_lamp_power("on", key="q", io=b, profile=PROFILE)
            self.assertEqual(r["status"], "refused")
            self.assertEqual(b.commands, [])


if __name__ == "__main__":
    unittest.main()
