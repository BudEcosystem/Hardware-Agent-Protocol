"""Deterministic whole-domain positive and negative image checkout. Quantities are fixture mm."""

import json, sys, tempfile, shutil
from pathlib import Path
import numpy as np
import cv2

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[2]))
from triAct.stage_datum.fixture import Fixture, profile, raster, camera_pose
from triAct.stage_datum.vision import decode
from triAct.stage_datum.reader import Reader
from triAct.stage_datum.replay import verify_archive


def run():
    rng = np.random.default_rng(9017)
    p = profile()
    errs = []
    rows = []
    xy = [(x, y) for x in np.linspace(-9, 9, 11) for y in np.linspace(-7, 7, 9)]
    xy.extend(rng.uniform([-9, -7], [9, 7], (35, 2)))
    for x, y in xy:
        shift = rng.uniform(-0.22, 0.22, 3)
        roll = rng.uniform(-0.18, 0.18)
        yaw = rng.uniform(-0.16, 0.16)
        m = decode(raster(p, [x, y], rng, pose=camera_pose(shift, roll), yaw=yaw), p)
        err = float(np.hypot(m["x_mm"] - x, m["y_mm"] - y))
        errs.append(err)
        rows.append(
            dict(
                gauge_xy=[x, y], decoded_xy=[m["x_mm"], m["y_mm"]], radial_error_mm=err
            )
        )
    negative = {}
    for name, opts in dict(
        missing_fixed=dict(skip=["37"]),
        missing_carriage=dict(skip=["78"]),
        extra_duplicate=dict(extra=[(False, "11", (40, 11))]),
        copied_wrong_id=dict(wrong={"60": "78"}),
        rotated_target=dict(yaw=7),
        disturbed_camera=dict(pose=camera_pose([4, 6.0, -2], 4)),
    ).items():
        try:
            decode(raster(p, [1, 0], rng, **opts), p)
        except ValueError as e:
            negative[name] = str(e)
        else:
            raise AssertionError(name)
    with tempfile.TemporaryDirectory() as tmp:
        r = Reader(Fixture(p, lambda: (4.1, -2.8), 954), tmp)
        a = r.measure("6d03cfe9a430e1875edbda8361e2fcb9")
        path = Path(tmp) / "samples" / (a["sample_sha256"] + ".zip")
        verify_archive(path, a)
        shutil.copyfile(path, P / "review/Fixture-sample.zip")
    report = dict(
        source="fixture",
        opencv=cv2.__version__,
        calibration_id=r.calibration_id,
        grid_samples=99,
        random_samples=35,
        rms_radial_error_mm=float(np.sqrt(np.mean(np.square(errs)))),
        worst_radial_error_mm=max(errs),
        max_accepted_fixture_radial_error_mm=p["radial_bound_mm"],
        rejects=negative,
        example=a,
        poses=rows,
    )
    assert max(errs) < p["radial_bound_mm"]
    (P / "review/pixels.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["rms_radial_error_mm"], report["worst_radial_error_mm"])


if __name__ == "__main__":
    run()
