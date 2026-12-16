"""Conditional shaft demand from the bending and twisting energy of the six routed spans."""

import csv
import json
import numpy as np
from joint_mount_chd_cable_spans import CLAMP, DEFAULT_RADIUS
from joint_mount_chd_roboflex import DEST, ROOT, MIDDLE, SELECTED, geometry, mismatch
from joint_mount_chd_roboflex_loads import static_components, model_for, CatalogMount

GROUPS = (ROOT, MIDDLE, (SELECTED,))


def energy(j, angles):
    ref = np.deg2rad(15 if j == 0 else 0)
    q, ix = np.unique(np.r_[angles, ref], return_inverse=True)
    result = np.zeros((len(q), 2))
    for lead in GROUPS[j]:
        *_, a, b = geometry(j, lead, q)
        length = lead.cut_mm if j == 2 else lead.length
        ends = np.deg2rad(
            lead.source_angle + lead.target_angle
            if j == 2
            else lead.departure + lead.arrival
        )
        straight_twist_length = (length - ends * DEFAULT_RADIUS) * 0.001
        phi = np.unwrap(mismatch(j, lead, q))
        phi -= phi[ix[-1]]
        # Integral of curvature squared on a circle equals its angle over radius.
        result[:, 0] += 0.5 * 1000 * (ends / DEFAULT_RADIUS + a[1] / a[0] + b[1] / b[0])
        result[:, 1] += 0.5 * phi**2 / straight_twist_length
    return result[ix[:-1]]


def derivative(j, grid, h=1e-5):
    return (energy(j, grid + h) - energy(j, grid - h)) / (2 * h)


def run():
    q = np.unique(np.load(CLAMP / "bench-motion/traces.npz")["q"], axis=0)
    model = model_for(CatalogMount)
    gravity, force = static_components(model, q)
    base = abs(gravity + model.jnt_stiffness * (q - model.qpos_spring)) + force
    prior = json.loads((DEST / "paired-loads.json").read_text())["helu_25469"]
    np.testing.assert_allclose(base.max(0), prior["per_axis_peak_nm"], atol=1e-7)
    coeff = np.zeros((2, *q.shape))
    fit = []
    for j in range(3):
        grid = np.linspace(q[:, j].min(), q[:, j].max(), 401)
        vals = derivative(j, grid)
        # Off-grid samples test interpolation; half the finite-difference step tests convergence.
        mid = (grid[1:] + grid[:-1]) / 2
        err_interp = np.max(
            abs(derivative(j, mid) - (vals[:-1] + vals[1:]) * 0.5), axis=0
        )
        err_step = np.max(abs(derivative(j, grid[::8], 5e-6) - vals[::8]), axis=0)
        assert max(err_interp) < 0.005 and max(err_step) < 1e-4
        for k in range(2):
            coeff[k, :, j] = np.interp(q[:, j], grid, vals[:, k])
        fit.append(
            dict(
                joint=j + 1,
                angle_deg=np.rad2deg(grid).tolist(),
                bend_torque_per_EI=vals[:, 0].tolist(),
                twist_torque_per_GJ=vals[:, 1].tolist(),
                tested_interpolation_error_per_unit=err_interp.tolist(),
                tested_derivative_error_per_unit=err_step.tolist(),
            )
        )
    rows = []
    for ei in (0.001, 0.01, 0.1):
        for gj in (0.001, 0.01, 0.1):
            elastic = ei * coeff[0] + gj * coeff[1]
            proof = abs(gravity + elastic) + force
            idx, j = np.unravel_index(proof.argmax(), proof.shape)
            rows.append(
                dict(
                    EI_Nm2=ei,
                    GJ_Nm2=gj,
                    peak_envelope_nm=proof[idx, j],
                    limiting_axis=j + 1,
                    minimum_margin_nm=14 - proof[idx, j],
                    max_abs_cable_torque_nm=abs(elastic).max(),
                )
            )
    with (DEST / "elastic-envelope.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with (DEST / "elastic-torque.json").open("w") as f:
        json.dump(
            dict(
                distinct_poses=len(q),
                reference_linear_springs_10n_peak_nm=base.max(),
                coefficient_curves=fit,
            ),
            f,
            indent=2,
        )
        f.write("\n")


if __name__ == "__main__":
    run()
