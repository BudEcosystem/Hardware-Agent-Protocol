"""Resolve six-axis arm loads at three mounting planes on the level bench."""

from itertools import product
import json

import numpy as np

from workcell.microscope_acceptance.acceptance import sources


def fastener_map(xy, z):
    """Map a world-origin wrench to equally stiff fasteners at their contact plane."""
    x, y = xy.T
    n = len(x)
    axial = np.linalg.pinv(np.array([np.ones(n), y, -x]))
    # Columns are Fx, Fy, Fz, Mx, My, Mz. Each row is a unit basis load.
    basis = np.eye(6)
    force = basis[:, :3]
    moment = basis[:, 3:] - np.cross([0, 0, z], force)
    result = np.empty((6, n, 3))
    result[:, :, 2] = np.column_stack((force[:, 2], moment[:, :2])) @ axial.T
    result[:, :, :2] = force[:, None, :2] / n + moment[:, 2, None, None] * np.stack(
        (-y, x), axis=1
    ) / (x @ x + y @ y)
    np.testing.assert_allclose(result.sum(axis=1), force, atol=1e-12)
    np.testing.assert_allclose(
        np.cross(np.column_stack((xy, np.full(n, z))), result).sum(axis=1),
        basis[:, 3:],
        atol=1e-12,
    )
    return result


def plane_weights(cad, gravity):
    """Assign each stationary gauge once while descending the stack."""
    weights = [np.zeros(6) for _ in range(3)]
    for name, item in cad.items():
        plane = (
            0 if name.startswith("Base seam") else 2 if name == "Support plate" else 1
        )
        force = item["mass_kg"] * gravity
        w = np.r_[force, np.cross(np.array(item["center_mm"]) / 1000, force)]
        for i in range(plane, 3):
            weights[i] += w
    return weights


def update_extremes(records, matrices, weights, states, loads, point):
    # Force passes through the same work point for every velocity at this pose.
    tool = np.column_stack((np.eye(3), np.cross(point, np.eye(3))))
    for label, matrix, weight in zip(
        ("root seam", "foot anchors", "frame anchors"), matrices, weights, strict=True
    ):
        forces = np.einsum("sk,kba->sba", loads + weight, matrix)
        effect = np.einsum("ik,kba->bia", tool, matrix)
        axial_allowance = 10 * np.linalg.norm(effect[:, :, 2], axis=1)
        # Triangle inequality for horizontal inertial load plus worst tool-force direction.
        shear_allowance = 10 * np.linalg.svd(effect[:, :, :2], compute_uv=False)[:, 0]
        values = dict(
            uplift_n=forces[:, :, 2] + axial_allowance,
            compression_n=-forces[:, :, 2] + axial_allowance,
            shear_upper_n=np.linalg.norm(forces[:, :, :2], axis=2) + shear_allowance,
        )
        row = records.setdefault(label, {})
        for key, val in values.items():
            i, bolt = np.unravel_index(val.argmax(), val.shape)
            if key not in row or row[key]["value"] < val[i, bolt]:
                row[key] = dict(
                    value=float(val[i, bolt]), fastener=int(bolt) + 1, **states[i]
                )


def run():
    sources()
    from joint_mount_chd25_loads import Fitted25, OUT, SPEED, Twin, sampled_pose
    from joint_mount_chd_foundation_dynamics import RootDynamics, groups
    from kit import LIMIT_DEG
    from twin import CLEARANCE_M

    dest = OUT / "foundation"
    cad = json.loads((dest / "cad-fit.json").read_bytes())
    layout = Fitted25.read(OUT / "six-axis.json")
    previous = json.loads((OUT / "loads-150.json").read_bytes())
    assert previous["assembly"] == layout.identity
    root = RootDynamics(layout)
    twin = Twin(layout)
    gravity = root.model.opt.gravity.copy()
    weights = plane_weights(cad["stationary_parts"], gravity)
    geom = groups()
    matrices = [fastener_map(xy, z) for xy, z, _ in geom]
    patterns = {
        k: (xy * 1000).tolist()
        for k, (xy, _, _) in zip(("root seam", "foot anchors", "frame anchors"), geom)
    }
    signs = np.array(list(product((-1, 1), repeat=layout.axes)))
    v = SPEED * signs
    a = -np.deg2rad(150) * signs
    zero = np.zeros(layout.axes)
    summary = {
        k: {} for k in ("static", "stop_start_150", "stop_trace_150", "stop_trace_180")
    }
    count = outside = corners = 0
    max_overhang = -np.inf
    residual = np.zeros(6)
    for i, pose in enumerate(sampled_pose(layout.axes)):
        data = twin.state(pose)
        if twin.clearance(data) < CLEARANCE_M:
            continue
        count += 1
        q = np.deg2rad(pose)
        w, stat, _, _ = root.sample(q, zero, zero)
        np.testing.assert_allclose(w, stat, atol=1e-9)
        pt = twin.load_point(data)
        state = dict(sample=i, pose_deg=pose.tolist())
        update_extremes(summary["static"], matrices, weights, [state], w[None], pt)
        system = stat + weights[-1]
        # Center of pressure under gravity in the plane of the square plate.
        overhang = 1000 * max(abs(system[3:5])) / abs(system[2]) - 90
        outside += int(overhang > 0)
        max_overhang = max(max_overhang, overhang)
        ok = np.all(np.abs(q + v * 0.05) <= np.deg2rad(LIMIT_DEG) + 1e-12, axis=1)
        states, wrenches = [], []
        for j in np.flatnonzero(ok):
            wrench, *_ = root.sample(q, v[j], a[j])
            wrenches.append(wrench)
            states.append(dict(**state, speed_sign=signs[j].tolist()))
        corners += len(states)
        update_extremes(
            summary["stop_start_150"], matrices, weights, states, np.array(wrenches), pt
        )
        if i % 50 == 0:
            j = np.flatnonzero(ok)[-1]
            residual = np.maximum(residual, root.check(q, v[j], a[j]))
    assert count == previous["clear"]
    for rate, filename in [(150, "loads-150.json"), (180, "loads.json")]:
        witness = json.loads((OUT / filename).read_bytes())["achieved_on_sample"][
            "upright_powered_stop"
        ]
        v0, acc = np.array(witness["speed_rad_s"]), np.array(witness["accel_rad_s2"])
        for sample in witness["stop_trace"]:
            t = sample["t"]
            q = np.deg2rad(witness["pose_deg"]) + v0 * t + 0.5 * acc * t * t
            data = twin.state(np.rad2deg(q))
            assert twin.clearance(data) >= CLEARANCE_M
            wrench, *_ = root.sample(q, v0 + acc * t, acc)
            update_extremes(
                summary[f"stop_trace_{rate}"],
                matrices,
                weights,
                [dict(t_s=t, pose_deg=np.rad2deg(q).tolist())],
                wrench[None],
                twin.load_point(data),
            )
            residual = np.maximum(residual, root.check(q, v0 + acc * t, acc))
    assert max(residual) < 1e-5
    result = dict(
        layout=layout.identity,
        arm_kg=previous["mass_kg"],
        base_stack_kg=float(weights[-1][2] / gravity[2]),
        poses_considered=previous["poses"],
        nominal_clear_poses=count,
        velocity_corners_checked=corners,
        stop_samples_per_trace=85,
        max_momentum_residual=residual.tolist(),
        gravity_com_outside_plate_poses=outside,
        max_com_overhang_mm=float(max_overhang),
        bolt_xy_mm=patterns,
        reactions=summary,
    )
    (dest / "reactions.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
