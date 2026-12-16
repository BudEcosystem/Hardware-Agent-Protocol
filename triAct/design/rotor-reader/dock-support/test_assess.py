"""Synthetic exercise of offline worksheet bounds; measurements here never enroll hardware."""

import json
import math
import sys
import unittest
from pathlib import Path

from assess import assess, template

P = Path(__file__).resolve().parent


def sample():
    j = template()
    for k, v in j.items():
        if v == "":
            j[k] = "synthetic " + k
    j.update(
        source="synthetic_test",
        u_point_um=0.28,
        u_force_N=0.15,
        approved_force_cap_N=20.6,
        u_travel_difference_mm=0.008,
        pin_diameter_min_mm=3.996,
        pin_diameter_max_mm=3.997,
        bush_diameter_min_mm=4.028,
        bush_diameter_max_mm=4.031,
    )
    for pose in j["travel"]:
        pose["glass_delta_mm"] = pose["nominal_mm"][:]
        pose["land_delta_mm"] = pose["nominal_mm"][:]
    for m in j["mounts"]:
        offset = 0.08 * m["mount"]
        m["repeat_register_marks_um"] = [[offset, 0.2] for _ in range(4)]
        for r in m["directions"]:
            a = math.radians(r["angle_deg"])
            v = [math.cos(a), math.sin(a)]

            def scaled(q):
                return [q * t for t in v]

            r.update(
                yoke_force_N=20.25,
                whole_force_N=20.25,
                yoke_zero_xy_um=[0, 0],
                yoke_loaded_xy_um=scaled(3),
                yoke_unloaded_xy_um=[0.1, 0],
                joint_zero_xy_um=[0, 0],
                joint_loaded_xy_um=scaled(14),
                register_before_marks_um=[[offset, 0.2]] * 4,
                register_loaded_marks_um=[[offset + 17 * v[0], 0.2 + 17 * v[1]]] * 4,
                register_unloaded_marks_um=[[offset + 0.06, 0.2]] * 4,
            )
    return j


def cap(result):
    return result["dimensional_samples_within_limits"]


class TestSurvey(unittest.TestCase):
    def test_nominal_and_blank(self):
        self.assertTrue(cap(assess(sample())))
        with self.assertRaises(ValueError):
            assess(template())

    def test_y_only_or_immobile_mount(self):
        for still in (False, True):
            j = sample()
            for row in j["travel"]:
                row["land_delta_mm"] = [0, 0 if still else row["nominal_mm"][1]]
            with self.assertRaises(ValueError):
                assess(j)

    def test_load_accuracy_and_identity(self):
        for key, value in [
            ("yoke_force_N", 20.0),
            ("whole_force_N", 20.6),
            ("yoke_force_N", float("nan")),
        ]:
            j = sample()
            j["mounts"][1]["directions"][1][key] = value
            with self.assertRaises(ValueError):
                assess(j)
        j = sample()
        j["mounts"][0]["directions"].pop()
        with self.assertRaises(ValueError):
            assess(j)

    def test_stiff_joint_can_hide_holder_deflection(self):
        j = sample()
        r = j["mounts"][0]["directions"][0]
        r["register_loaded_marks_um"] = [[25, 0]] * 4
        a = assess(j)
        self.assertFalse(cap(a))
        self.assertIn("whole_elastic_um", a["failed"])

    def test_off_axis_hysteresis_and_remount(self):
        j = sample()
        r = j["mounts"][0]["directions"][3]
        r["yoke_unloaded_xy_um"] = [7, 5]
        self.assertIn("support_return_um", assess(j)["failed"])
        j = sample()
        j["mounts"][2]["repeat_register_marks_um"] = [[7, 3]] * 4
        self.assertIn("remount_um", assess(j)["failed"])

    def test_joint_and_yaw(self):
        j = sample()
        r = j["mounts"][0]["directions"][0]
        r["joint_loaded_xy_um"] = [23, 0]
        self.assertIn("joint_radial_um", assess(j)["failed"])
        j = sample()
        r = j["mounts"][0]["directions"][0]
        r["register_loaded_marks_um"] = [[0, -39], [0, -39], [0, 39], [0, 39]]
        self.assertIn("loaded_register_um", assess(j)["failed"])

    def test_fit_range_and_missing_proof(self):
        for k, v in [
            ("pin_diameter_max_mm", 4.01),
            ("bush_diameter_min_mm", 4.0),
            ("u_point_um", 0),
            ("feature_id", ""),
        ]:
            j = sample()
            j[k] = v
            with self.assertRaises(ValueError):
                assess(j)


if __name__ == "__main__":
    if "--receipt" in sys.argv:
        out = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(TestSurvey)
        )
        if not out.wasSuccessful():
            raise SystemExit(1)
        (P / "review/synthetic.json").write_text(
            json.dumps(
                dict(tests_passed=out.testsRun, result=assess(sample())), indent=2
            )
            + "\n"
        )
    else:
        unittest.main()
