"""Test the relative-angle channels independently of the bearing stiffness fit."""

import numpy as np

from joint_mount_chd_tilt_bench import (
    ANGLES,
    OUT,
    head_template,
    qualified_reduce,
    read,
    save,
    write_json,
)
from joint_mount_chd_tilt_challenge import synthetic


def checks(fault=None):
    rng = np.random.default_rng(83833)
    data = head_template()
    for n, r in enumerate(data):
        r["acquired_s"] = n if r["epoch"] == "before" else n + 400
        r["housing_temp_c"] = 23 if r["thermal"] == "cold" else 48
        actual = np.array([float(r["nominal_" + k]) for k in ANGLES]) + rng.uniform(
            -0.2, 0.2, 4
        )
        if fault == "master stalled":
            actual.fill(0)
        ref = actual + rng.uniform(-0.1, 0.1, 4)
        heads = actual + [77, -55, 33, 26] + rng.uniform(-0.2, 0.2, 4)
        if fault == "housing stuck":
            heads[2:] = 0
        elif fault == "axis swapped":
            heads[:2] = heads[1::-1]
        elif fault == "differential attenuation":
            heads[:2] -= 0.35 * (actual[:2] - actual[2:])
        r.update(zip(("ref_" + k for k in ANGLES), ref, strict=True))
        r.update(zip(ANGLES, heads, strict=True))
        r.update(
            serial="SYNTHETIC-CHD",
            fixture_id="SYNTHETIC-FIXTURE",
            calibration_id="SYNTHETIC-BOUNDS",
            master_id="SYNTHETIC-TRANSFER",
            reference_error_urad=0.3,
        )
    return data


def run():
    normal = checks()
    save(OUT / "synthetic-head-checks.csv", normal)
    recovered = read(OUT / "synthetic-head-checks.csv")
    results = {}
    for case in (
        "stiff",
        "weak-diagonal",
        "warm-remount",
        "uncertain-heads",
        "mixed-slip",
        "at-threshold",
        "preload-changed",
    ):
        rows, cfg = synthetic(case)
        results[case] = qualified_reduce(rows, cfg, recovered)
    for fault in (
        "master stalled",
        "housing stuck",
        "axis swapped",
        "differential attenuation",
    ):
        rows, cfg = synthetic(
            "housing-unobserved" if fault == "housing stuck" else "weak-diagonal"
        )
        if fault == "differential attenuation":
            # A common-mode check still looks nominal. The corrupted load sweep
            # would overstate the true weakest stiffness if admitted on its own.
            for r in rows:
                for rotor, housing in zip(ANGLES[:2], ANGLES[2:], strict=True):
                    r[rotor] = r[housing] + 0.65 * (r[rotor] - r[housing])
            from joint_mount_chd_tilt_bench import reduce

            assert reduce(rows, cfg)["status"] == "meets target"
        results[fault] = qualified_reduce(rows, cfg, checks(fault))
        assert results[fault]["status"] == "unresolved"
    write_json(OUT / "head-validation.json", results)
    pairs = [
        (expected, *synthetic(case))
        for case, expected in (
            ("stiff", "meets target"),
            ("weak-diagonal", "below target"),
        )
    ]
    budget_rows = []
    for torque_error in (0.025, 0.05, 0.1, 0.2):
        for head_error in (0.25, 0.5, 0.8, 1, 1.25, 1.5, 2, 3, 4):
            outcomes = []
            for expected, data, base in pairs:
                budget = dict(
                    base,
                    angle_channel_error_urad=head_error,
                    moment_component_error_nm=torque_error,
                )
                record = qualified_reduce(data, budget, recovered)
                outcomes.append((record["status"], expected))
            budget_rows.append(
                dict(
                    moment_component_error_nm=torque_error,
                    angle_channel_error_urad=head_error,
                    stiff=outcomes[0][0],
                    weak=outcomes[1][0],
                    both_resolved=all(s == e for s, e in outcomes),
                )
            )
    save(OUT / "instrument-budget-screen.csv", budget_rows)


if __name__ == "__main__":
    run()
