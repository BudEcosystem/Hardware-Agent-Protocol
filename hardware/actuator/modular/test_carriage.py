"""Commissioning regressions for the staged scanner and the measured exposures."""

import json
from types import SimpleNamespace

import mujoco
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from assembly_scan.scan_motion.carriage import OUT, recipes, targets
from assembly_scan.scan_motion.carriage_machine import make_model
from assembly_scan.scan_motion.carriage_route import retract
from assembly_scan.scan_motion.carriage_hms import CarriageBatch


def stored(name):
    return json.loads((OUT / name).read_bytes())


def test_all_mounted_pupil_poses_and_retraction():
    entry = next(
        e
        for e in stored("commission.json")
        if e["name"] == "six-folded" and e["swivel"]
    )
    m = make_model(dict(recipes())[entry["name"]], entry["B"], True)
    d = mujoco.MjData(m)
    goals = targets()
    for r in entry["rows"]:
        for mode in r["modes"]:
            g = goals[r["site"]]
            x = np.array(mode["x"])
            assert max(abs(x[3:])) <= np.deg2rad(65.000001)
            d.qpos[:] = x
            mujoco.mj_forward(m, d)
            p = d.site("arm-work_point")
            basis = Rotation.from_quat(g["quaternion"])
            assert np.linalg.norm(p.xpos * 1000 - g["xyz_mm"]) < 0.003
            assert (
                basis * Rotation.from_matrix(p.xmat.reshape(3, 3))
            ).magnitude() < np.deg2rad(0.002)
            d.qpos[:] = retract(x, g)
            mujoco.mj_forward(m, d)
            assert (
                np.linalg.norm(
                    p.xpos * 1000 - g["xyz_mm"] + 40 * basis.inv().as_matrix()[:, 2]
                )
                < 0.003
            )


def test_partial_authorization_and_weak_drive():
    with pytest.raises(ValueError, match="including master/half/90"):
        CarriageBatch.require(
            SimpleNamespace(
                missing=["master/half/90"],
                acquisition={"accepted_images": 66, "executed_sites": 66},
            )
        )
    fault = stored("thrust-fault.json")
    assert not fault["passed"] and fault["reason"] == "encoder following error"
    assert fault["shutters"] == [] and fault["slide_error_mm"][2] > 0.05


def test_measured_images_match_shutters():
    import hashlib

    run = stored("execution.json")
    images = stored("captures/observations.json")
    assert run["passed"] and len(run["shutters"]) >= 10
    assert [(s["site"], s["time_s"]) for s in run["shutters"]] == [
        (s["site"], s["time_s"]) for s in images
    ]
    for s in images:
        assert (
            hashlib.sha256((OUT / "captures" / s["file"]).read_bytes()).hexdigest()
            == s["sha256"]
        )


def test_loaded_carriage_geometry_and_independent_master():
    run = stored("revision125/execution.json")
    changes = stored("revision125/route.json")["branch_changes"]
    deformation = stored("revision125/quill-deformation.json")
    assert run["passed"] and run["maximum_measured_angle_deg"] <= 65
    assert {c["site"] for c in changes} == {"3-3/side-1", "2-1/side-1"}
    assert [f["site"] for f in deformation] == [r["site"] for r in run["shutters"]]
    assert max(f["pupil_error_mm"] for f in deformation) < 0.05
    assert len(stored("master-survey/master-check.json")) == 6
    assert set(stored("route.json")["remaining_sites"]) == {"6-2/socket"}


def test_measured_sweep_and_flexible_frames():
    import hashlib

    run = stored("revision125/execution.json")
    checked = stored("revision125/swept-clearance.json")
    assert (
        checked["passed"] and checked["ticks"] == round(run["duration_s"] / 0.002) + 1
    )
    assert min(checked["min_arm_self_bound_mm"], checked["min_external_bound_mm"]) >= 3
    for folder in ("revision125/captures", "revision125/estimated-flex-captures"):
        images = stored(folder + "/observations.json")
        assert [(r["site"], r["time_s"]) for r in images] == [
            (s["site"], s["time_s"]) for s in run["shutters"]
        ]
        for image in images:
            assert (
                hashlib.sha256((OUT / folder / image["file"]).read_bytes()).hexdigest()
                == image["sha256"]
            )
