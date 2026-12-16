"""Offline examples. Every record here is generated in a temporary synthetic fixture."""

import csv
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest

from .dock_article import FAILURES, PHASES, assess
from .dock_qualification import load


class ArticleEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "article.json"
        self.m = dict(
            schema="triact.loader.dock-article/1",
            source="fixture",
            design_sha256=load()["design_sha256"],
            article_id="offline-example",
            stand_id="bench",
            loader_uid="loader-1",
            cassette_id="cassette-a",
            stage_reader_uid="cam-a",
            stage_mount_id="mount-a",
            gauge_uid="g1",
            force_gauge_uid="f1",
            gauge_radial_uncertainty_mm=0.002,
            specified_lateral_proof_n=20,
            target_gauge_xy_mm=[0, 0],
            traces=[],
        )
        for key in (
            "dimensional_certificate",
            "force_certificate",
            "interlock_drawings",
        ):
            self.m[key] = self.file(key + ".txt", ("SIMULATED RECORD " + key).encode())
        for key in (
            "stage_calibration_sha256",
            "fixture_setup_sha256",
            "independent_interlock_sha256",
        ):
            self.m[key] = hashlib.sha256(
                ("example fixture " + key).encode()
            ).hexdigest()
        for kind in (*PHASES, *sorted(FAILURES)):
            for i in range(8 if kind in PHASES else 1):
                self.trace(kind, i)
        self.save()

    def file(self, name, data):
        (self.root / name).write_bytes(data)
        return dict(file=name, sha256=hashlib.sha256(data).hexdigest())

    def save(self):
        self.path.write_text(json.dumps(self.m))

    def trace(self, kind, index):
        phases = PHASES.get(kind, ("inhibit", "inhibit"))
        lines = []
        for t, phase in enumerate(phases):
            angle = math.radians(index * 45)
            r = 0.60 if kind == "outside" else 0.44 if phase == "free" else 0.014
            operating = phase in ("load_insert", "return_pull", "return_grip")
            open_clip = phase in ("load_insert", "return_pull")
            lines.append(
                dict(
                    gauge_uid="g1",
                    force_gauge_uid="f1",
                    time_ms=5 * t,
                    x_mm=r * math.cos(angle),
                    y_mm=r * math.sin(angle),
                    lateral_load_n=21 if phase == "held" else 0,
                    phase=phase,
                    challenge=kind if kind in FAILURES else "none",
                    retracted=int(
                        phase in ("free", "clear") or kind == "both_contacts"
                    ),
                    seated=int(
                        phase not in ("free", "clear", "inhibit")
                        or kind == "both_contacts"
                    ),
                    focus_clear=int(kind != "lost_park"),
                    clip_open=int(open_clip),
                    clip_closed=int(not open_clip and kind != "clip_error"),
                    xy_power=0,
                    ext_power=int(operating),
                    extending=int(operating),
                    exchange_request=1,
                    power_ok=int(kind != "power_loss"),
                    sampler_alive=int(kind != "lost_sampler"),
                )
            )
        name = f"{kind}-{index}.csv"
        self.m["traces"].append(dict(kind=kind, **self.file(name, self.csv(lines))))

    @staticmethod
    def csv(rows):
        s = io.StringIO()
        w = csv.DictWriter(s, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
        return s.getvalue().encode()

    def alter(self, name, find, **changes):
        trace = next(t for t in self.m["traces"] if t["file"] == name)
        rows = list(csv.DictReader((self.root / name).read_text().splitlines()))
        row = next(r for r in rows if r["phase"] == find)
        row.update(changes)
        trace.update(self.file(name, self.csv(rows)))
        self.save()

    def test_complete_eight_directions_two_handoffs_and_eight_faults(self):
        result = assess(self.path, "fixture")
        self.assertEqual(result["trace_count"], 24)
        self.assertAlmostEqual(result["worst_seated_radial_including_gauge_mm"], 0.016)
        self.assertEqual(result["smallest_peak_lateral_proof_n"], 21)
        self.assertFalse(result["hardware_motion_authorized"])
        with self.assertRaisesRegex(ValueError, "source"):
            assess(self.path, "hardware")

    def test_tampered_original_has_no_qualification(self):
        original = self.root / self.m["traces"][0]["file"]
        original.write_bytes(original.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            assess(self.path, "fixture")

    def test_unapplied_fault_cannot_be_credited(self):
        self.alter("lost_park-0.csv", "inhibit", focus_clear="1")
        with self.assertRaisesRegex(ValueError, "fault input"):
            assess(self.path, "fixture")

    def test_asserted_seat_cannot_override_independent_gauge(self):
        self.alter("return-2.csv", "return_grip", x_mm=".039")
        with self.assertRaisesRegex(ValueError, "seat tolerance"):
            assess(self.path, "fixture")

    def test_energized_xy_during_handoff_refuses(self):
        self.alter("load-4.csv", "load_insert", xy_power="1")
        with self.assertRaisesRegex(ValueError, "XY inhibit"):
            assess(self.path, "fixture")


if __name__ == "__main__":
    unittest.main()
