"""Synthetic controls for the installed-guide worksheet and recorded insertion replay."""

import csv
import json
from pathlib import Path

import numpy as np

from joint_mount_chd_guide_bench import COLUMNS, reduce_sweep, schedule
from joint_mount_chd_guide_tensor import fit_tensors, matrix
import joint_mount_chd_guide_holdout as holdout

DEST = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/bearing-loads/guide-calibration"
)
CASES = dict(
    uniform=(175, 175, 0),
    between_rays=(145, 300, 22.5),
    soft_tangent=(90, 240, 15),
    soft_vertical=(90, 240, 105),
)


def compliance(principal, angle):
    a = np.radians(angle)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    return (rot / np.array(principal)) @ rot.T


def fixture_rows(principal, angle):
    for i, (install, az, branch, nominal) in enumerate(schedule()):
        u = np.array([np.cos(np.radians(az)), np.sin(np.radians(az))])
        f = nominal + 0.07 * np.sin(i)
        c = compliance(principal, angle + (install - 1) * 0.5)
        # Independent geometry offsets, mounting and local compliance;
        # indicated force and both channels have bounded deterministic errors.
        mount_c = c - np.eye(2) / 600
        center = u @ np.array([0.032, -0.008]) * install
        journal = center + 0.06 + f * (u @ c @ u) + 0.00035 * np.sin(0.7 * i)
        liner = center + f * (u @ mount_c @ u) + 0.00030 * np.cos(0.3 * i)
        yield dict(
            zip(
                COLUMNS,
                (install, az, branch, nominal, f + 0.019 * np.cos(i), journal, liner),
            )
        )


def blind_rows(principal, angle, skew=0.0):
    for index, (install, az, nominal) in enumerate(holdout.schedule()):
        theta = np.radians(az)
        u = np.array([np.cos(theta), np.sin(theta)])
        cross = np.array([-u[1], u[0]])
        c = compliance(principal, angle + (install - 1) * 0.5)
        # A skew term is invisible in u.T @ C @ u on every training ray.
        c += np.array([[0, -skew], [skew, 0]])
        force = nominal + 0.08 * np.cos(index)
        travel = np.array([0.032 * install, -0.008]) + 0.06 * u + c @ u * force
        values = (
            install,
            az,
            nominal,
            force + 0.015 * np.sin(index),
            u @ travel + 0.00025 * np.cos(index),
            cross @ travel + 0.00020 * np.sin(index),
        )
        yield dict(zip(holdout.COLUMNS, values))


def blind_checks():
    fits = json.loads((DEST / "synthetic-fits.json").read_text())
    evidence = {}
    for case in (*CASES, "skew_fault"):
        name = "between_rays" if case == "skew_fault" else case
        weak, stiff, angle = CASES[name]
        path = DEST / f"blind-{case}.csv"
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, holdout.COLUMNS)
            writer.writeheader()
            writer.writerows(
                blind_rows((weak, stiff), angle, 0.0015 if case == "skew_fault" else 0)
            )
        with path.open() as f:
            evidence[case] = holdout.evaluate(
                csv.DictReader(f), fits[name]["fits"], 0.001, 0.05
            )
    (DEST / "blind-results.json").write_text(json.dumps(evidence, indent=2) + "\n")
    return evidence


def calibrate():
    DEST.mkdir(exist_ok=True)
    results = {}
    for name, (weak, stiff, angle) in CASES.items():
        path = DEST / f"synthetic-{name}.csv"
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, COLUMNS)
            writer.writeheader()
            writer.writerows(fixture_rows((weak, stiff), angle))
        with path.open() as f:
            readout = reduce_sweep(csv.DictReader(f), 0.001, 0.05)
        fits = fit_tensors(readout)
        for install, fit in fits.items():
            c = compliance((weak, stiff), angle + (int(install) - 1) * 0.5)
            vertices = [matrix(v) for v in fit["vertices_yz_mm_n"]]
            # Independent off-grid vector response, incl. displacement
            # perpendicular to the applied force. Compare at 13 N and 0.06 gap.
            errors = []
            for az in np.radians(np.arange(11.25, 360, 22.5)):
                u = np.array([np.cos(az), np.sin(az)])
                normal = np.array([-u[1], u[0]])
                for observer in (u, normal):
                    true = observer @ (0.06 * u + 13 * c @ u)
                    limits = [observer @ (0.06 * u + 13 * v @ u) for v in vertices]
                    assert min(limits) - 1e-12 <= true <= max(limits) + 1e-12
                    errors.append(max(limits) - min(limits))
            fit["largest_holdout_displacement_interval_mm"] = max(errors)
        results[name] = dict(
            synthetic_principal_stiffness_n_mm=[weak, stiff],
            first_weak_axis_deg=angle,
            ray_lower_bound_n_mm=readout[
                "minimum_tested_direction_stiffness_lower_bound_n_mm"
            ],
            fits=fits,
        )
    (DEST / "synthetic-fits.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


if __name__ == "__main__":
    calibrate()
    blind_checks()
