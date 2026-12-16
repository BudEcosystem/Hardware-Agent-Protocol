import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest

from .focus_park import load_survey


class ParkSurvey(unittest.TestCase):
    def test_bounds_include_both_outer_sample_brackets_and_gauge_uncertainty(self):
        now = time.time()
        ref = dict(uid="board", scope_id="stand", mount_id="clamp")
        ascending = [i / 20 for i in range(-130, 51)]

        def rows(zs, lo, hi):
            return [[z, "inside" if lo <= z <= hi else "outside"] for z in zs]

        base = dict(
            **ref,
            schema="triact.focus-park/1",
            evidence="measured",
            station_id="a",
            qualification_id="q",
            gauge_id="indicator",
            surveyed_utc=now - 1,
            expires_utc=now + 60,
            uncertainty_mm=0.02,
            rising=rows(ascending, -3.5, -2.2),
            falling=rows(ascending[::-1], -3.6, -2.3),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "park.json"

            def read(obj, *, fingerprint=None):
                path.write_text(json.dumps(obj))
                return load_survey(
                    path,
                    fingerprint or hashlib.sha256(path.read_bytes()).hexdigest(),
                    ref,
                )

            bounds = read(base)
            self.assertAlmostEqual(bounds["lo_mm"], -3.67)
            self.assertAlmostEqual(bounds["hi_mm"], -2.13)
            for changed in (
                dict(evidence="fixture"),
                dict(falling=base["falling"][::4]),
                dict(expires_utc=now - 1),
                dict(rising=rows(ascending, -4.0, -2.2)),
                dict(mount_id="other"),
                dict(falling=rows(ascending[::-1], 9, 10)),
                dict(uncertainty_mm=float("nan")),
                dict(
                    rising=[
                        [z, "outside" if z == -3.0 else v] for z, v in base["rising"]
                    ]
                ),
            ):
                with (
                    self.subTest(changed=next(iter(changed))),
                    self.assertRaises(ValueError),
                ):
                    read({**base, **changed})
            with self.assertRaisesRegex(ValueError, "hash"):
                read(base, fingerprint="0" * 64)
