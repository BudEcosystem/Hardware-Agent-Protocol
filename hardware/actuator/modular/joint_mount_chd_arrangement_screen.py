"""Evaluate the same CHD rotary primitive on indexed layouts and tilted installations."""

import argparse
from itertools import product
import json
import math
from pathlib import Path

import mujoco
import numpy as np
from scipy.stats import qmc

from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_precision import OUT as CHD, matrix, project
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_trial import candidate_chain
from joint_mount_socket_limits import skew
from kit import EXITS, Layout, ROOT, LIMIT_DEG, transform
from twin import Twin, CLEARANCE_M

DEST = CHD / "arrangement-screen"
EXAMPLES = ("spindle", "camera-wrist", "planar", "spatial", "pickup-rack", "five-axis", "six-axis")


def tilt_limit(g, force_cap, limit):
    """Smallest inclination from upright permitting a shaft overload; any azimuth."""
    a = np.abs(g[:, 2])
    b = np.linalg.norm(g[:, :2], axis=1)
    mag = np.hypot(a, b)
    if np.any(a + force_cap > limit):
        return 0.0
    active = mag + force_cap > limit
    if not np.any(active):
        return 90.0
    return float(
        np.degrees(
            np.min(
                np.arctan2(b[active], a[active])
                - np.arccos(np.clip((limit - force_cap[active]) / mag[active], -1, 1))
            )
        )
    )


def sampled_pose(axes):
    corners = np.array(list(product((-LIMIT_DEG, LIMIT_DEG), repeat=axes)))
    interior = (
        2 * qmc.Sobol(axes, scramble=True, seed=714).random_base2(10) - 1
    ) * LIMIT_DEG
    return np.vstack((np.zeros(axes), corners, interior))


def check_witness(twin, row):
    m = twin.model
    initial = m.opt.gravity.copy()
    try:
        m.opt.gravity[:] = row["gravity_m_s2"]
        d = twin.state(row["q_deg"])
        jac = np.empty((3, m.nv))
        mujoco.mj_jac(m, d, jac, None, twin.load_point(d), m.body("flange").id)
        tau = d.qfrc_bias - jac.T @ np.array(row["tool_force_n"])
        assert math.isclose(abs(tau[row["axis"] - 1]), row["demand_nm"], abs_tol=1e-7)
    finally:
        m.opt.gravity[:] = initial


def best_mount(G, tool):
    """Bound the best fixed base orientation across every sampled pose and axis."""
    incl, azi = np.meshgrid(np.arange(0, 91), np.arange(0, 360), indexing="ij")
    t, p = np.radians(incl.ravel()), np.radians(azi.ravel())
    dirs = np.column_stack((np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)))
    directions = dirs[360 - 1 :]  # the pole is identical at all azimuths
    best = np.inf
    for start in range(0, len(directions), 180):
        group = directions[start : start + 180]
        demand = (np.abs(G @ group.T) + tool[:, None]).max(axis=0)
        i = demand.argmin()
        if demand[i] < best:
            best = float(demand[i])
            normal = group[i]
    # Any unit normal, up to sign, is within half a grid cell in both
    # angles. Arc distance is bounded by Euclidean distance in these two
    # coordinates since the longitude metric coefficient never exceeds one.
    radius = math.radians(math.sqrt(0.5))
    gap = np.max(np.linalg.norm(G, axis=1)) * 2 * math.sin(radius / 2)
    return dict(
        lower_nm=max(0, best - gap),
        attained_nm=best,
        gravity_direction=(-normal).tolist(),
        grid_spacing_deg=1,
    )


def check_compliance(layout, parts, row):
    frames, end = layout.frames(row["q_deg"])
    pt = end[:3, 3] + end[:3, :3] @ np.array(layout.work_point_mm)
    C = np.zeros((3, 3))
    qs = iter(row["q_deg"])
    for (kind, _), frame in zip(layout.modules, frames, strict=True):
        out = frame @ EXITS[kind]
        if kind != "joint":
            C += project(out, pt, parts[kind])
            continue
        out = out @ transform(roll_z=next(qs))
        C += project(frame @ transform(z=132), pt, parts["stator-carrier"]) + project(
            out, pt, parts["rotor-adapter"]
        )
        for i, stiff in enumerate((125000, 125000, 13000)):
            arm = pt - frame[:3, 3] - 88.05 * frame[:3, 2]
            j = np.cross(frame[:3, i], arm)
            C += np.outer(j, j) / (1000 * stiff)
    np.testing.assert_allclose(
        np.linalg.norm(C @ row["force_n"]), row["mm"], rtol=1e-9, atol=1e-9
    )


def review(layout_file):
    spec = Layout.read(layout_file)
    # These manifests use the standard terminal payload. Refuse to silently
    # substitute the mass, geometry or inertia of a configured attachment.
    extra = set(spec.to_spec()) - {
        "revision",
        "modules",
        "payload_kg",
        "payload_offset_mm",
    }
    if extra:
        raise ValueError("supply a bare primitive layout with its terminal payload")
    layout = CandidateLayout(
        spec.modules,
        spec.payload_kg,
        spec.payload_offset_mm,
        joint_mount="TA90-A/CHD20-simulation-13000",
    )
    twin = Twin(layout)
    ks = layout.mount_properties["simulated_motor"]
    cap = ks["drive_effort_cap_nm"]
    load = 10.0
    degrees = sampled_pose(layout.axes)
    fea = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    parts = {k: np.array(v[-1]["compliance"]) for k, v in fea["parts"].items()}
    assert all(
        digest(ROOT / "generated" / (k + ".step")) == v
        for k, v in fea["step_sha256"].items()
    )
    parts.update({k: matrix(CHD, k) for k in ("rotor-adapter", "stator-carrier")})
    tips, C, _ = candidate_chain(
        layout, np.radians(degrees), parts, bearing_stiffness=125000
    )
    r = tips[:, :3, :3] @ np.asarray(layout.work_point_mm)
    X = np.concatenate((np.broadcast_to(np.eye(3), (len(r), 3, 3)), -skew(r)), axis=2)
    tip_C = X @ C @ X.transpose(0, 2, 1)
    lam, dirs = np.linalg.eigh(tip_C)
    data = mujoco.MjData(twin.model)
    axes = twin.output_ids
    mass = twin.model.body_subtreemass[axes, None]
    g0 = np.linalg.norm(twin.model.opt.gravity)
    worst = {}
    all_g = []
    all_tool = []
    above_rated = 0
    count = 0
    fails = dict(upright=0, wall=0, any=0)
    lowest = 90.0
    inclination_pose = None
    for n, q in enumerate(degrees):
        data.qpos[:] = np.deg2rad(q)
        mujoco.mj_forward(twin.model, data)
        if twin.clearance(data) < CLEARANCE_M:
            continue
        count += 1
        tip = twin.load_point(data)
        np.testing.assert_allclose(
            tip, (tips[n, :3, 3] + r[n]) / 1000, atol=1e-8, rtol=0
        )
        z = data.xaxis
        p = data.xanchor
        g = mass * g0 * np.cross(z, data.subtree_com[axes] - p)
        np.testing.assert_allclose(data.qfrc_bias, g[:, 2], atol=1e-8, rtol=0)
        J = np.cross(z, tip - p)
        loads = load * np.linalg.norm(J, axis=1)
        all_g.append(g)
        all_tool.append(loads)
        above_rated += int(np.max(np.abs(g[:, 2]) + loads) > 58)
        angle = tilt_limit(g, loads, cap)
        if angle < lowest or inclination_pose is None:
            lowest = angle
            inclination_pose = q.tolist()
        for key, values in (
            ("upright", np.abs(g[:, 2])),
            ("wall", np.linalg.norm(g[:, :2], axis=1)),
            ("any", np.linalg.norm(g, axis=1)),
        ):
            combined = values + loads
            i = int(np.argmax(combined))
            val = float(combined[i])
            fails[key] += int(val > cap)
            if key in worst and val <= worst[key]["demand_nm"]:
                continue
            grav = np.array([0.0, 0.0, -g0])
            if key != "upright":
                v = g[i].copy()
                if key == "wall":
                    v[2] = 0
                grav = (
                    -g0 * v / np.linalg.norm(v)
                    if np.linalg.norm(v) > 1e-12
                    else (np.array([g0, 0, 0]) if key == "wall" else grav)
                )
            sign = 1.0 if -np.dot(g[i], grav) >= 0 else -1.0
            F = (
                -sign * load * J[i] / np.linalg.norm(J[i])
                if loads[i] > 1e-12
                else np.zeros(3)
            )
            worst[key] = dict(
                demand_nm=val,
                axis=i + 1,
                q_deg=q.tolist(),
                gravity_m_s2=grav.tolist(),
                tool_force_n=F.tolist(),
                gravity_only_nm=float(values[i]),
                tool_nm=float(loads[i]),
            )
        deflection = load * lam[n, -1]
        if "deflection" not in worst or deflection > worst["deflection"]["mm"]:
            worst["deflection"] = dict(
                mm=deflection,
                q_deg=q.tolist(),
                force_n=(load * dirs[n, :, -1]).tolist(),
                work_point_m=tip.tolist(),
            )
    if not count:
        raise ValueError(
            "no sampled configuration clears the base and nonadjacent parts"
        )
    for k in fails:
        check_witness(twin, worst[k])
    check_compliance(layout, parts, worst["deflection"])
    mounting = best_mount(np.concatenate(all_g), np.concatenate(all_tool))
    return dict(
        mount_minimax=mounting,
        above_rated_upright=above_rated,
        source=str(layout_file.name),
        source_sha256=digest(layout_file),
        assembly=layout.identity,
        layout=layout.to_spec(),
        axes=layout.axes,
        body_mass_kg=twin.model.body_mass.sum(),
        sampled=len(degrees),
        clear=count,
        above_drive_cap=fails,
        drive_cap_nm=cap,
        first_tilt_deg=lowest,
        tilt_witness_q=inclination_pose,
        worst=worst,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--layout", type=Path)
    cli.add_argument("--out", type=Path)
    a = cli.parse_args()
    if bool(a.layout) != bool(a.out):
        cli.error("--layout and --out must be given together")
    if a.layout:
        write_json(a.out, review(a.layout))
    else:
        DEST.mkdir(exist_ok=True)
        data = {name: review(ROOT / "layouts" / (name + ".json")) for name in EXAMPLES}
        write_json(DEST / "arrangements.json", data)
        for name, row in data.items():
            write_json(DEST / (name + ".json"), row["layout"])
