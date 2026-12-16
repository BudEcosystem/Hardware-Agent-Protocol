"""Fit a measured differential shaft torque campaign to the routed-cable energy model."""

import argparse
import csv
import json
from pathlib import Path
import numpy as np
from scipy.optimize import linprog
from joint_mount_chd_roboflex import DEST


def schedule():
    curves = json.loads((DEST / "elastic-torque.json").read_text())[
        "coefficient_curves"
    ]
    rows = []
    features = []
    for row in curves:
        j = row["joint"]
        grid = row["angle_deg"]
        for i, pos in enumerate(np.linspace(grid[0], grid[-1], 13)):
            for direction in (-1, 1):
                rows.append(
                    dict(
                        joint=j,
                        position_deg=round(pos, 6),
                        approach=direction,
                        phase="holdout" if i % 3 == 1 else "fit",
                        bare_nm="",
                        dressed_nm="",
                        gravity_delta_nm="",
                        gravity_error_nm="",
                        each_reading_error_nm="",
                    )
                )
                coeff = np.zeros(8)
                coeff[:2] = [
                    np.interp(pos, grid, row[k])
                    for k in ("bend_torque_per_EI", "twist_torque_per_GJ")
                ]
                coeff[1 + j] = 1
                coeff[4 + j] = direction
                features.append(coeff)
    return rows, np.array(features)


def fit(observations):
    design, A = schedule()
    if len(observations) != len(design):
        raise ValueError(
            "need one paired reading at every enrolled pose and approach direction"
        )
    for obs, spec in zip(observations, design, strict=True):
        if not (
            int(obs["joint"]) == spec["joint"]
            and int(obs["approach"]) == spec["approach"]
            and abs(float(obs["position_deg"]) - spec["position_deg"]) < 1e-6
            and obs["phase"] == spec["phase"]
        ):
            raise ValueError("measurement order or enrolled pose identity differs")
    torque = np.array(
        [
            float(r["dressed_nm"]) - float(r["bare_nm"]) - float(r["gravity_delta_nm"])
            for r in observations
        ]
    )
    error = 2 * np.array([float(r["each_reading_error_nm"]) for r in observations])
    gravity_error = np.array([float(r["gravity_error_nm"]) for r in observations])
    if not np.isfinite(gravity_error).all() or min(gravity_error) < 0:
        raise ValueError(
            "require finite nonnegative uncertainty for the differential gravity correction"
        )
    if not np.isfinite(torque).all() or not np.isfinite(error).all() or min(error) <= 0:
        raise ValueError(
            "require finite torque and positive calibrated measurement errors"
        )
    error += gravity_error
    train = np.array([r["phase"] == "fit" for r in observations])
    a = A[train]
    if np.linalg.matrix_rank(a) < a.shape[1]:
        raise ValueError("calibration cannot resolve the fitted parameters")
    names = [
        "EI_Nm2",
        "GJ_Nm2",
        *(f"J{j}_bias_nm" for j in range(1, 4)),
        *(f"J{j}_direction_nm" for j in range(1, 4)),
    ]
    kwargs = dict(
        A_ub=np.r_[a, -a],
        b_ub=np.r_[torque[train] + error[train], -torque[train] + error[train]],
        bounds=[(0, None)] * 2 + [(None, None)] * 6,
        method="highs",
    )

    def bounds(c):
        low = linprog(c, **kwargs)
        high = linprog(-c, **kwargs)
        if not low.success or not high.success:
            raise ValueError(
                "no bounded material and hysteresis fit within the stated reading errors"
            )
        return np.array([low.fun, -high.fun])

    params = {n: bounds(c).tolist() for n, c in zip(names, np.eye(8), strict=True)}
    hold = []
    for idx in np.flatnonzero(~train):
        low, high = bounds(A[idx])
        miss = max(low - torque[idx] - error[idx], torque[idx] - error[idx] - high, 0.0)
        hold.append(
            dict(
                row=int(idx),
                interval_nm=[low, high],
                measured_differential_nm=torque[idx],
                miss_beyond_error_nm=miss,
            )
        )
    return dict(
        accepted=all(r["miss_beyond_error_nm"] < 1e-8 for r in hold),
        fit_rows=int(train.sum()),
        holdout_rows=len(hold),
        coefficient_intervals=params,
        holdout=hold,
    )


def synthesize():
    rows, A = schedule()
    with (DEST / "torque-bench.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    known = np.array([0.032, 0.024, 0.14, -0.10, 0.03, 0.04, -0.02, 0.01])
    for i, row in enumerate(rows):
        # Synthetic paired readings use deterministic sub-resolution perturbations.
        row["bare_nm"] = 2 * np.sin(i)
        row["gravity_delta_nm"] = 0.08 * np.cos(i * 0.127)
        row["gravity_error_nm"] = 0.0002
        row["dressed_nm"] = (
            row["bare_nm"]
            + row["gravity_delta_nm"]
            + A[i] @ known
            + 0.0005 * np.cos(0.24 * i)
        )
        row["each_reading_error_nm"] = 0.002
    nominal = fit(rows)
    assert nominal["accepted"] and all(
        lo <= k <= hi
        for k, (lo, hi) in zip(
            known, nominal["coefficient_intervals"].values(), strict=True
        )
    )
    bad = next(r for r in rows if r["phase"] == "holdout")
    bad["dressed_nm"] += 0.2
    disturbed = fit(rows)
    assert not disturbed["accepted"]
    report = dict(
        synthetic=True, truth=known.tolist(), nominal=nominal, offset_holdout=disturbed
    )
    (DEST / "synthetic-torque-fit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("capture", type=Path, nargs="?")
    a = p.parse_args()
    if a.capture:
        with a.capture.open(newline="") as f:
            result = fit(list(csv.DictReader(f)))
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["accepted"] else 1)
    synthesize()
