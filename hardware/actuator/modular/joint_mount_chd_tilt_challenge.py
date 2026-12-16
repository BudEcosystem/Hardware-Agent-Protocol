"""Blind synthetic challenges for the CHD tilt worksheet, including rigid fixture rotation."""

from copy import deepcopy
import hashlib

import numpy as np

from joint_mount_chd_tilt_bench import (
    ANGLES,
    DEFAULT,
    LOAD,
    OUT,
    SOURCE,
    matrix,
    read,
    reduce,
    save,
    template,
    witness,
    write_json,
)

CASES = {
    "stiff": "meets target",
    "weak-diagonal": "below target",
    "warm-remount": "below target",
    "at-threshold": "unresolved",
    "uncertain-heads": "unresolved",
    "mixed-slip": "unresolved",
    "housing-unobserved": "below target",
    "preload-changed": "unresolved",
}


def synthetic(case):
    rng = np.random.default_rng(4821)
    rows = template()
    cfg = deepcopy(DEFAULT)
    if case == "uncertain-heads":
        cfg["angle_channel_error_urad"] = 8.0
    for n, r in enumerate(rows):
        r["acquired_s"] = 100 + n
        weak = case == "weak-diagonal" or (
            case == "warm-remount" and r["remount"] == "B" and r["thermal"] == "warm"
        )
        low = 105000 if weak else 125000 if case == "at-threshold" else 150000
        principal = np.diag(1e6 / np.array([low, 240000.0]))
        angle = np.deg2rad(45)
        R = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        C = R @ principal @ R.T
        for k in (*LOAD, "angle_deg"):
            r[k] = r["target_" + k] + rng.uniform(-0.015, 0.015)
        m = np.array([r["mx_nm"], r["my_nm"]])
        housing = np.array([[3.2, 0.45], [0.45, 3.8]]) @ m + [80, -60]
        relative = C @ m + [17, 36]
        if case == "mixed-slip" and r["ray"] == "service" and r["step"] == "3":
            relative[1] += 25
        if case == "preload-changed" and r["ray"] == "service" and r["step"] == "2":
            r["fz_n"] += 3
        rotor = housing + relative
        heads = np.r_[rotor, housing]
        if case == "housing-unobserved":
            heads[2:] = 0
        r.update(zip(ANGLES, heads + rng.uniform(-0.2, 0.2, 4), strict=True))
        r.update(
            serial="SYNTHETIC-CHD",
            fixture_id="SYNTHETIC-FIXTURE",
            calibration_id="SYNTHETIC-BOUNDS",
            housing_temp_c=(23 if r["thermal"] == "cold" else 48)
            + rng.uniform(-0.2, 0.2),
        )
    return rows, cfg


def run():
    OUT.mkdir(exist_ok=True, parents=True)
    reports = {}
    for case, expected in CASES.items():
        rows, cfg = synthetic(case)
        result = reduce(rows, cfg)
        assert result["status"] == expected, (case, result)
        if case in ("stiff", "weak-diagonal"):
            file = OUT / (case + "-synthetic.csv")
            save(file, rows)
            assert reduce(read(file), cfg) == result
            result["worksheet_sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
        reports[case] = result
    w = witness()
    m = np.array([float(w["mx_nm"]), float(w["my_nm"])])
    for case in ("stiff", "weak-diagonal"):
        block = reports[case]["blocks"]["A-cold"]
        C = matrix(np.mean(block["compliance_bounds_urad_nm"], axis=1))
        block["nominal_service_tilt_urad"] = (C @ m).tolist()
        block["nominal_axis_apparent_stiffness_nm_rad"] = (1e6 / np.diag(C)).tolist()
    write_json(
        OUT / "synthetic-validation.json",
        dict(
            physically_validated=False,
            assumed_target_nm_rad=125000,
            source_sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
            coincident_service_witness=w,
            cases=reports,
        ),
    )
    for key, r in reports.items():
        print(
            key,
            r["status"],
            [
                (k, [round(v) for v in b["weak_axis_stiffness_bounds_nm_rad"]])
                for k, b in r.get("blocks", {}).items()
                if "weak_axis_stiffness_bounds_nm_rad" in b
            ][:1],
        )


if __name__ == "__main__":
    run()
