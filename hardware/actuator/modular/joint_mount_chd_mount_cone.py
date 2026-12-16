"""Bound static shaft torque throughout the fitted four-axis pickup's joint travel."""

import argparse
from itertools import product
import json
from pathlib import Path

import mujoco
import numpy as np

from joint_mount_chd_layout import CandidateLayout, OUT, digest
from kit import LIMIT_DEG
from twin import CLEARANCE_M, Twin

LAYOUT = OUT / "simulation/13000/layout.json"
DEST = OUT / "arrangement-screen/mount-cone"
STEP_DEG = 1
# Padding for floating-point evaluation, in Nm for gravity and metres for the tool.
PAD = 1e-8


def contact_point(data, distance_mm):
    tcp = data.site("tcp")
    return tcp.xpos + 0.001 * distance_mm * tcp.xmat.reshape(3, 3)[:, 2]


def basis(angles):
    angles = np.deg2rad(angles)
    return np.stack((np.ones_like(angles), np.cos(angles), np.sin(angles)), axis=-1)


def levers(plant, data, angles, contact_mm):
    """Gravity moment vector (Nm at 1 g) and tool force lever vector (m) per shaft."""
    data.qpos[:] = np.deg2rad(angles)
    mujoco.mj_kinematics(plant.model, data)
    mujoco.mj_comPos(plant.model, data)
    mass = plant.model.body_subtreemass[plant.output_ids, None]
    gravity = (
        9.81
        * mass
        * np.cross(data.xaxis, data.subtree_com[plant.output_ids] - data.xanchor)
    )
    tool = np.cross(data.xaxis, contact_point(data, contact_mm) - data.xanchor)
    return np.concatenate((gravity, tool), axis=-1)


def coefficients(plant, contact_mm):
    # A downstream revolute joint enters a point location as one rigid rotation.
    # Rotations upstream of the shaft rotate both factors of its cross product.
    # The result has degree at most one in sin/cos of each individual hinge angle.
    nodes = [0, 120, -120]
    data = mujoco.MjData(plant.model)
    values = np.stack(
        [levers(plant, data, [0, *q], contact_mm) for q in product(nodes, repeat=3)]
    )
    weights = np.linalg.inv(basis(nodes))
    return np.einsum(
        "ia,jb,kc,abcnv->ijknv",
        weights,
        weights,
        weights,
        values.reshape(3, 3, 3, 4, 6),
    )


def components(x):
    return np.stack(
        (
            np.abs(x[..., 2]),
            np.linalg.norm(x[..., :2], axis=-1),
            np.linalg.norm(x[..., 3:], axis=-1),
        ),
        axis=-1,
    )


def continuous_upper(coeff, segments):
    points = basis(np.linspace(-LIMIT_DEG, LIMIT_DEG, segments + 1))
    largest = np.zeros((4, 3))
    for first in points:
        sample = np.einsum(
            "i,yj,zk,ijknv->yznv", first, points, points, coeff, optimize=True
        )
        largest = np.maximum(largest, components(sample).max(axis=(0, 1)))
    # Tensor linear interpolation is a convex combination of vertices.
    # Its vector error is bounded by h^2/8 times the sum of the three
    # one-coordinate second derivative suprema (linear interpolation has norm 1).
    # Each differentiated nonconstant sine/cosine basis has magnitude <= 1.
    norms = components(coeff)
    second = sum(np.take(norms, [1, 2], axis=i).sum(axis=(0, 1, 2)) for i in range(3))
    error = np.deg2rad(2 * LIMIT_DEG / segments) ** 2 / 8 * second + PAD
    return largest + error, error


def cone_demand(bounds, angle_deg, force_n):
    axial, lateral, tool = bounds.T
    theta = np.minimum(np.deg2rad(angle_deg), np.arctan2(lateral, axial))
    return axial * np.cos(theta) + lateral * np.sin(theta) + force_n * tool


def threshold(bounds, torque_nm, force_n):
    # Restrict the reported threshold to a bracketed crossing in [0,90].
    if (
        not cone_demand(bounds, 0, force_n).max()
        < torque_nm
        < cone_demand(bounds, 90, force_n).max()
    ):
        raise ValueError("no bracketed inclination threshold")
    lo, hi = 0.0, 90.0
    for _ in range(48):
        mid = (lo + hi) / 2
        if cone_demand(bounds, mid, force_n).max() <= torque_nm:
            lo = mid
        else:
            hi = mid
    return lo, hi


def native_check(plant, coeff, contact_mm):
    # Compare with native static inverse dynamics and the tool Jacobian under
    # arbitrary signed gravity and force, including nonzero first joint angles.
    rng = np.random.default_rng(20261204)
    worst = 0.0
    model = plant.model
    initial = model.opt.gravity.copy()
    data = mujoco.MjData(model)
    try:
        for _ in range(256):
            angles = rng.uniform(-LIMIT_DEG, LIMIT_DEG, 4)
            field = rng.normal(size=3)
            field /= np.linalg.norm(field)
            force = rng.normal(size=3)
            force *= 10 / np.linalg.norm(force)
            model.opt.gravity[:] = -9.81 * field
            data.qpos[:] = np.radians(angles)
            mujoco.mj_forward(model, data)
            jac = np.empty((3, 4))
            mujoco.mj_jac(
                model,
                data,
                jac,
                None,
                contact_point(data, contact_mm),
                model.body("flange").id,
            )
            native = data.qfrc_bias - jac.T @ force
            b = basis(angles[1:])
            fit = np.einsum("i,j,k,ijknv->nv", *b, coeff)
            _, c, s = basis(angles[0])
            R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
            predicted = fit[:, :3] @ R.T @ field - fit[:, 3:] @ R.T @ force
            worst = max(worst, float(np.max(np.abs(native - predicted))))
    finally:
        model.opt.gravity[:] = initial
    if worst >= PAD:
        raise ValueError(f"inverse dynamics residual {worst}")
    return worst


def native_home_witness(plant, inclination, force_n, contact_mm):
    # The root's gravity moment and work-point lever both point along +Y at
    # home. A tilt about X and a -Y tool force therefore add on the root shaft.
    model = plant.model
    initial = model.opt.gravity.copy()
    try:
        theta = np.deg2rad(inclination)
        model.opt.gravity[:] = -9.81 * np.array([0, np.sin(theta), np.cos(theta)])
        d = plant.state([0] * 4)
        torques = np.empty(4)
        mujoco.mj_rne(model, d, 0, torques)
        applied = np.zeros(4)
        mujoco.mj_applyFT(
            model,
            d,
            np.array([0.0, -force_n, 0.0]),
            np.zeros(3),
            contact_point(d, contact_mm),
            model.body("flange").id,
            applied,
        )
        return float(abs((torques - applied)[0]))
    finally:
        model.opt.gravity[:] = initial


def plot_envelope(upper, guard, cap):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8.5, 4.9), layout="constrained")
    angles = np.linspace(0, 90, 361)
    for force, color in ((0, "#3775a1"), (5, "#318260"), (10, "#a34722")):
        values = [cone_demand(upper, angle, force).max() for angle in angles]
        ax.plot(angles, values, color=color, lw=2, label=f"{force} N tool force")
    for limit, title in (
        (guard, "HMS holding limit"),
        (cap, "drive effort cap"),
        (58, "catalog rated torque"),
    ):
        ax.axhline(limit, color="#555555", ls=":", lw=1)
        ax.text(89, limit + 0.8, f"{limit:g} N·m  {title}", ha="right", fontsize=8)
    ax.set(
        xlim=(0, 90),
        ylim=(0, 78),
        xlabel="Maximum base inclination from upright (degrees)",
        ylabel="Maximum static shaft torque (N·m)",
        title="CHD-20 pickup · 0.25 kg payload · 25–50 mm force application",
    )
    ax.grid(axis="x", alpha=0.18)
    ax.legend(loc="upper left", frameon=False)
    fig.savefig(DEST / "mounting-envelope.pdf")
    plt.close(fig)


def evaluate(layout, contact_mm):
    plant = Twin(layout)
    home = plant.state([0] * 4)
    np.testing.assert_allclose(home.xaxis[0], [0, 0, 1], atol=1e-14)
    assert plant.clearance(home) >= CLEARANCE_M
    coeff = coefficients(plant, contact_mm)
    residual = native_check(plant, coeff, contact_mm)
    lower = components(levers(plant, home, [0] * 4, contact_mm))
    upper, pad = continuous_upper(coeff, 2 * LIMIT_DEG // STEP_DEG)
    cap = layout.mount_properties["simulated_motor"]["drive_effort_cap_nm"]
    results = []
    for force in (0, 5, 10):
        for limit in (plant.continuous_torque_limit_nm / 2, cap, 58):
            lo = threshold(upper, limit, force)[0]
            hi = threshold(lower, limit, force)[1]
            assert lo < hi and hi - lo < 0.02
            witness = native_home_witness(plant, hi + 0.001, force, contact_mm)
            assert (
                witness > limit
                and native_home_witness(plant, lo, force, contact_mm) < limit
            )
            results.append(
                dict(
                    force_n=force,
                    limit_nm=limit,
                    all_poses_through_deg=lo,
                    home_crossing_deg=hi,
                    overload_witness_deg=hi + 0.001,
                    overload_witness_nm=witness,
                    home_limiting_joint=int(np.argmax(cone_demand(lower, hi, force)))
                    + 1,
                )
            )
    demand = [
        dict(
            inclination_deg=t,
            home_nm=cone_demand(lower, t, 10).max(),
            upper_nm=cone_demand(upper, t, 10).max(),
        )
        for t in (0, 4, 5, 6, 10, 15, 17, 17.5, 18, 30, 45, 50, 60, 90)
    ]
    prior = json.loads((DEST.parent / "arrangements.json").read_bytes())["pickup-rack"]
    assert prior["assembly"] == layout.identity
    if contact_mm == layout.work_point_mm[2]:
        np.testing.assert_allclose(
            results[-2]["home_crossing_deg"], prior["first_tilt_deg"], atol=1e-9, rtol=0
        )
    result = dict(
        assembly=layout.identity,
        force_contact_mm=contact_mm,
        layout_sha256=digest(LAYOUT),
        source_sha256=digest(Path(__file__)),
        payload_kg=layout.payload_kg,
        payload_offset_mm=layout.payload_offset_mm,
        travel_deg=[-LIMIT_DEG, LIMIT_DEG],
        grid_step_deg=STEP_DEG,
        numeric_padding=PAD,
        native_checks=256,
        native_max_error_nm=residual,
        clear_home_gap_mm=plant.clearance(home) * 1000,
        bounds_columns=["gravity_axial_nm", "gravity_horizontal_nm", "tool_lever_m"],
        home_components=lower.tolist(),
        all_pose_component_bounds=upper.tolist(),
        interpolation_padding=pad.tolist(),
        thresholds=results,
        force10_cone_demands=demand,
    )
    return result


def main():
    layout = CandidateLayout.read(LAYOUT)
    DEST.mkdir(parents=True, exist_ok=True)
    tables = []
    for contact, filename in ((25, "bounds.json"), (50, "distal-bounds.json")):
        result = evaluate(layout, contact)
        (DEST / filename).write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n"
        )
        tables.append(result["all_pose_component_bounds"])
    # The tool lever varies affinely between the contact planes, so its norm is
    # bounded by its endpoint maximum throughout this interval.
    cap = layout.mount_properties["simulated_motor"]["drive_effort_cap_nm"]
    plot_envelope(np.maximum(*tables), Twin.continuous_torque_limit_nm / 2, cap)


def installation_screen(inclination_deg, uncertainty_deg, force_n):
    values = (inclination_deg, uncertainty_deg, force_n)
    if not np.all(np.isfinite(values)) or min(values) < 0:
        raise ValueError("supply finite nonnegative bounds")
    maximum = inclination_deg + uncertainty_deg
    if maximum > 90 or force_n > 10:
        raise ValueError(
            "the study covers inclination through 90 degrees and forces through 10 N"
        )
    layout = CandidateLayout.read(LAYOUT)
    enrolled = json.loads((DEST.parent / "arrangements.json").read_bytes())[
        "pickup-rack"
    ]
    if layout.identity != enrolled["assembly"]:
        raise ValueError("the installed configuration differs from the studied pickup")
    plant = Twin(layout)
    np.testing.assert_allclose(plant.state([0] * 4).xaxis[0], [0, 0, 1], atol=1e-14)
    # Regenerate the bounds so a copied or edited review table cannot permit a move.
    tables = [
        continuous_upper(coefficients(plant, plane), 2 * LIMIT_DEG // STEP_DEG)[0]
        for plane in (25, 50)
    ]
    nm = cone_demand(np.maximum(*tables), maximum, force_n)
    limit = Twin.continuous_torque_limit_nm / 2
    return dict(
        assembly=layout.identity,
        inclination_deg=inclination_deg,
        uncertainty_deg=uncertainty_deg,
        inclination_upper_deg=maximum,
        force_bound_n=force_n,
        force_contact_range_mm=[25, 50],
        joint_upper_nm=nm.tolist(),
        holding_limit_nm=limit,
        whole_range_inside_static_holding_limit=bool(nm.max() <= limit),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command")
    sub.add_parser("build", help="recompute both contact-plane bounds and their figure")
    check = sub.add_parser(
        "check", help="screen an inclination with bounded measurement error"
    )
    for key in ("inclination-deg", "uncertainty-deg", "force-n"):
        check.add_argument("--" + key, type=float, required=True)
    args = cli.parse_args()
    if args.command == "check":
        report = installation_screen(
            args.inclination_deg, args.uncertainty_deg, args.force_n
        )
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["whole_range_inside_static_holding_limit"] else 1)
    main()
