"""Test a guide capture stroke over explicitly assumed CHD stiffness values."""

from itertools import product
import json
import numpy as np
from kit import EXITS, ROOT, Layout, transform
from joint_mount_chd_precision import OUT, matrix
from joint_mount_guide_contact import Guide, solve
from joint_mount_guide_study import local_curve
from pickup_rack import radial
from pickup_guide_geometry import ENTRY


def propagate(frame, flange, C):
    R = frame[:3, :3]
    X = np.zeros((6, 6))
    X[:3, :3] = X[3:, 3:] = R
    X[:3, 3:] = np.cross(R.T, flange - frame[:3, 3]).T
    return X @ C @ X.T


def response(layout, angles, parts):
    frames, tip = layout.frames(np.degrees(angles))
    flange = tip[:3, 3]
    elastic = np.zeros((6, 6))
    tilt = np.zeros_like(elastic)
    gears = []
    angles = iter(np.degrees(angles))
    for (kind, _), f in zip(layout.modules, frames, strict=True):
        if kind != "joint":
            elastic += propagate(f @ EXITS[kind], flange, parts[kind])
            continue
        elastic += propagate(f @ transform(z=132), flange, parts["stator-carrier"])
        elastic += propagate(
            f @ transform(z=160, roll_z=next(angles)), flange, parts["rotor-adapter"]
        )
        for j, axis in enumerate(f[:3, :3].T):
            # Mid-housing plane is an explicit bearing location assumption.
            arm = flange - (f[:3, 3] + 88.05 * f[:3, 2])
            jac = np.r_[np.cross(axis, arm), axis]
            if j == 2:
                gears.append(jac)
            else:
                tilt += np.outer(jac, jac)
    J = np.stack(gears, axis=1)
    return tip, elastic, J @ J.T, tilt, J


def run(
    torsions=(5000, 13000, 30000),
    bearings=(30000, 100000, 300000),
    guides=(50, 100),
    output=OUT / "focus-capture.json",
):
    layout = Layout.read(OUT.parent / "layout.json")
    parts = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}
    passive = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    parts.update(
        {p: np.array(v[-1]["compliance"]) for p, v in passive["parts"].items()}
    )
    stroke = local_curve(80, np.linspace(25, 0, 101))
    pose, elastic, gear, tilt, J = [
        np.stack(v) for v in zip(*[response(layout, q, parts) for q in stroke])
    ]
    directions = np.array([d for d in product((-1, 0, 1), repeat=3) if any(d)], float)
    directions *= 10 / np.linalg.norm(directions, axis=1)[:, None]
    load = np.repeat(directions, len(stroke), axis=0)

    def repeat(a):
        return np.tile(a, (len(directions), 1, 1))

    rows = []
    for torsion, bearing in product(torsions, bearings):
        C = elastic + gear / (1000 * torsion) + tilt / (1000 * bearing)
        for installed in guides:
            for offset in ((0, 0), (0.05, 0), (-0.05, 0), (0, 0.05), (0, -0.05)):
                guide = Guide(
                    stiffness_n_mm=installed,
                    radial_gap_mm=0.06,
                    friction=0.30,
                    center_yz_mm=offset,
                )
                for slide in (-1, 1):
                    r = solve(
                        repeat(pose),
                        repeat(C),
                        repeat(J),
                        np.zeros((len(load), 4)),
                        radial(80),
                        load,
                        0.004,
                        guide,
                        slide=slide,
                        nonlinear_reference_gear=False,
                    )
                    engaged = r["nose"] >= -20
                    error = float(r["lateral_mm"][engaged].max())
                    nose = r["free_nose_mm"].reshape(-1, len(stroke))
                    assert (
                        np.all(np.diff(nose, axis=1) > 0)
                        and np.all(nose[:, 0] < ENTRY)
                        and np.all(nose[:, -1] > ENTRY)
                    )
                    first = (nose >= ENTRY).argmax(axis=1)
                    margins = r["free_capture_margin_mm"].reshape(nose.shape)
                    indices = np.arange(len(first))
                    margin = float(
                        np.minimum(
                            margins[indices, first], margins[indices, first - 1]
                        ).min()
                    )
                    angle = float(r["tilt_deg"][engaged].max())
                    rows.append(
                        dict(
                            gear_nm_rad=torsion,
                            bearing_nm_rad=bearing,
                            installed_n_mm=installed,
                            center_mm=offset,
                            slide=slide,
                            max_lateral_mm=error,
                            max_tilt_deg=angle,
                            free_inlet_margin_mm=margin,
                            within=error <= 0.25 and angle <= 0.25 and margin > 0,
                        )
                    )
    report = []
    for torsion, bearing, installed in product(torsions, bearings, guides):
        group = [
            r
            for r in rows
            if (r["gear_nm_rad"], r["bearing_nm_rad"], r["installed_n_mm"])
            == (torsion, bearing, installed)
        ]
        report.append(
            dict(
                gear_nm_rad=torsion,
                bearing_nm_rad=bearing,
                installed_n_mm=installed,
                passed=all(r["within"] for r in group),
                worst_lateral_mm=max(r["max_lateral_mm"] for r in group),
                minimum_capture_margin_mm=min(r["free_inlet_margin_mm"] for r in group),
            )
        )
    output.write_text(
        json.dumps(
            dict(
                samples=len(rows) * len(load),
                directions=directions.tolist(),
                groups=report,
                rows=rows,
            ),
            indent=2,
        )
        + "\n"
    )
    print(report)


if __name__ == "__main__":
    run()
