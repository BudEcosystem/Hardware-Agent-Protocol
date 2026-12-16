"""Gravity stability and equivalent rigid-group mounting reactions for the CHD arm."""

from hashlib import sha256
import json

import mujoco
import numpy as np

from joint_mount_chd_static import BASE, OUT, MOTOR_KG, MOTOR_RADIUS_M, chd_model
from kit import Layout
from twin import build


def cross_matrix(r):
    return np.cross(r, np.eye(3)).T


def solve_group(xy, point, weight_n, gravity_moment, cg_allowance_nm):
    """Equal axial and lateral stiffness, rigid plates. Positive axial force is uplift."""
    n = len(xy)
    x, y = xy.T
    axial = np.array([np.ones(n), y, -x])
    pinv = np.linalg.pinv(axial)
    tool_wrench = cross_matrix(point)
    influence = pinv @ np.vstack(([0, 0, 1], tool_wrench[:2]))
    gravity = pinv @ np.r_[-weight_n, gravity_moment[:2]]
    allowance = cg_allowance_nm * np.linalg.norm(pinv[:, 1:], axis=1)
    high = gravity + 10 * np.linalg.norm(influence, axis=1) + allowance
    low = gravity - 10 * np.linalg.norm(influence, axis=1) - allowance
    shear = []
    residual = 0.0
    for i, coeff in enumerate(influence):
        # The continuous-ball axial extremizer is replayed as a full wrench.
        force = 10 * coeff / np.linalg.norm(coeff)
        moment = np.cross(point, force) + gravity_moment
        demand = gravity + influence @ force
        independent = np.r_[force[2] - weight_n, moment[:2]]
        residual = max(residual, np.max(np.abs(axial @ demand - independent)))
        # Equal shear translation plus tangential torsion around group centroid.
        shear_map = np.eye(3)[:2] / n + np.outer(
            [-y[i], x[i]], tool_wrench[2]
        ) / np.sum(x * x + y * y)
        shear.append(10 * np.linalg.svd(shear_map, compute_uv=False)[0])
    return dict(
        uplift_n=float(max(high)),
        compression_n=float(-min(low)),
        shear_n=float(max(shear)),
        uplift_index=int(high.argmax()),
        uplift_tool_force_n=(
            10 * influence[high.argmax()] / np.linalg.norm(influence[high.argmax()])
        ).tolist(),
        equilibrium_residual=float(residual),
    )


def run():
    dest = OUT / "foundation"
    geometry = json.loads((dest / "fit.json").read_bytes())["dimensions"]
    report = json.loads((OUT / "static-loads.json").read_bytes())
    layout = Layout.read(BASE / "layout.json")
    assert report["layout_reference"] == layout.identity
    model, _ = chd_model(
        layout, build(layout)[0], json.loads((OUT / "geometry.json").read_bytes())
    )
    data = mujoco.MjData(model)
    g = model.opt.gravity
    cg_margin = layout.axes * MOTOR_RADIUS_M * MOTOR_KG * np.linalg.norm(g)
    foot = geometry["foot_mass_kg"]
    steel = geometry["support_mass_kg"]
    # Account for the very small eccentricity of the foot's key and clamp holes.
    foot_cg = np.array(geometry["foot_cg_mm"]) * 0.001
    xy = np.array([[-1, -1], [-1, 1], [1, -1], [1, 1]]) * 0.04 / np.sqrt(2)
    groups = [
        ("root-seam", xy, 0, 0.0),
        (
            "foot-anchors",
            np.array(geometry["foot_anchor_xy_mm"]) * 0.001,
            geometry["foot_contact_z_mm"] * 0.001,
            foot,
        ),
        (
            "frame-bolts",
            np.array(geometry["frame_bolt_xy_mm"]) * 0.001,
            geometry["frame_contact_z_mm"] * 0.001,
            foot + steel,
        ),
    ]
    cases = []
    tip_lever = 0.0
    for index, case in enumerate(report["cases"]):
        data.qpos[:] = np.radians(case["target_deg"])
        mujoco.mj_forward(model, data)
        first = (model.body_mass[:, None] * data.xipos).sum(axis=0)
        moment = np.cross(first, g)
        assert abs(np.linalg.norm(moment[:2]) - case["gravity_root_nm"]) < 1e-8
        tcp = data.site("tcp")
        for offset in (0.025, 0.050):
            point = tcp.xpos + offset * tcp.xmat.reshape(3, 3)[:, 2]
            for name, pattern, z, added in groups:
                lever = point - [0, 0, z]
                m = moment + (np.cross(foot * foot_cg, g) if added else 0)
                weight = (model.body_mass.sum() + added) * np.linalg.norm(g)
                row = solve_group(pattern, lever, weight, m, cg_margin)
                if name == "frame-bolts":
                    tip_lever = max(tip_lever, np.linalg.norm(lever))
                    # Center of pressure at a horizontal support plane under gravity alone.
                    cg_xy = np.array([m[1], -m[0]]) / weight
                    row["cg_overhang_beyond_square_mm"] = float(
                        1000
                        * (max(abs(cg_xy)) - geometry["support_half_width_mm"] * 0.001)
                    )
                cases.append(
                    dict(group=name, pose=index, tool_offset_mm=offset * 1000, **row)
                )
    bounds = {}
    for name, *_ in groups:
        selected = [r for r in cases if r["group"] == name]
        bounds[name] = {
            k: max(selected, key=lambda r: r[k])[k]
            for k in ("uplift_n", "compression_n", "shear_n")
        }
        bounds[name]["peak_uplift_case"] = max(selected, key=lambda r: r["uplift_n"])
    frame = [r for r in cases if "cg_overhang_beyond_square_mm" in r]
    residual = max(r["equilibrium_residual"] for r in cases)
    assert residual < 1e-8
    # An additive base-motion allocation of 0.04 mm is below the smallest
    # lateral margin in the short-delay engaged-stop study.
    stops = OUT / "simulation/13000/engaged-stops/acceptance.json"
    available = 0.25 - json.loads(stops.read_bytes())["maximum_lateral_mm"]
    allocate = 0.04
    assert 0 < allocate < available
    result = dict(
        poses=len(report["cases"]),
        load_cases=len(cases),
        centered_arm_kg=model.body_mass.sum(),
        four_motor_cg_moment_allowance_nm=cg_margin,
        maximum_force_equilibrium_residual=residual,
        groups=bounds,
        whole_plate_gravity_only=dict(
            outside_pose_count=len(
                {r["pose"] for r in frame if r["cg_overhang_beyond_square_mm"] > 0}
            ),
            max_overhang_mm=max(r["cg_overhang_beyond_square_mm"] for r in frame),
            min_overhang_mm=min(r["cg_overhang_beyond_square_mm"] for r in frame),
        ),
        incremental_support_motion=dict(
            max_tool_lever_m=tip_lever,
            available_lateral_margin_mm=available,
            allocated_mm=allocate,
            force_n=10,
            each_mode_mm=allocate / 2,
            translation_stiffness_n_mm=10 / (allocate / 2),
            tilt_stiffness_nm_rad=10 * tip_lever**2 / (allocate / 2 * 0.001),
        ),
        source_sha256={
            str(p.relative_to(BASE)): sha256(p.read_bytes()).hexdigest()
            for p in [OUT / "static-loads.json", dest / "fit.json", stops]
        },
        cases=cases,
    )
    (dest / "static-reactions.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}, indent=2))


if __name__ == "__main__":
    run()
