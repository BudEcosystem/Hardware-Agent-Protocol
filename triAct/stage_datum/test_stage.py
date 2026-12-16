import unittest
from pathlib import Path
import secrets
import tempfile
from zipfile import ZipFile
import numpy as np
from .fixture import Fixture, profile, raster, camera_pose
from .vision import decode
from .reader import Reader
from .replay import verify_archive


class Stage(unittest.TestCase):
    def test_archive(self):
        with tempfile.TemporaryDirectory() as d:
            p = profile()
            r = Reader(Fixture(p, lambda: (2.6, -3.4), 991), d)
            nonce = secrets.token_hex(16)
            a = r.measure(nonce)
            raw = Path(d) / "samples" / (a["sample_sha256"] + ".zip")
            self.assertLess(
                np.linalg.norm(np.array([a["x_mm"], a["y_mm"]]) - [2.6, -3.4]),
                a["uncertainty_mm"],
            )
            self.assertEqual(verify_archive(raw, a), a)
            with self.assertRaises(ValueError):
                Reader(Fixture(p, lambda: (0, 0)), d).measure(nonce)
            with self.assertRaises(ValueError):
                verify_archive(raw, {**a, "x_mm": 55.0})
            alternate = Path(d) / "altered.zip"
            with ZipFile(raw) as z, ZipFile(alternate, "w") as o:
                for name in z.namelist():
                    o.writestr(
                        name, z.read("first.jpg" if name == "second.jpg" else name)
                    )
            with self.assertRaises(ValueError):
                verify_archive(alternate)

    def test_bad_pose(self):
        p = profile()
        rng = np.random.default_rng(19)
        for args in (
            dict(skip=["11"]),
            dict(skip=["60"]),
            dict(extra=[(False, "11", (47, 11))]),
            dict(wrong={"60": "78"}),
            dict(yaw=7),
            dict(pose=camera_pose([6, 3, -7], 4.0)),
        ):
            with self.subTest(args=str(args)):
                with self.assertRaises(ValueError):
                    decode(raster(p, [1.0, 2.0], rng, **args), p)
        with self.assertRaises(ValueError):
            decode(raster(p, [11.0, 0.0], rng), p)
        wrong = profile()
        wrong["fixed_mm"]["11"] = [30.0, 19.0]
        with self.assertRaises(ValueError):
            decode(raster(p, [0.0, 0.0], rng), wrong)

    def test_between_exposures(self):
        with tempfile.TemporaryDirectory() as d:
            positions = iter([(0, 0), (1.1, 0)])
            r = Reader(Fixture(profile(), lambda: next(positions)), d)
            with self.assertRaisesRegex(ValueError, "disagree"):
                r.measure(secrets.token_hex(16))

    def test_source(self):
        p = profile()
        p["source"] = "hardware"
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                Reader(Fixture(p, lambda: (0, 0)), d)
