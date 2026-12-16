"""Six-axis holding, powered deceleration and friction demand using fitted CAD masses."""

from itertools import combinations, product
import json

import mujoco
import numpy as np

from joint_mount_chd25_layout import OUT, Fitted25
from joint_mount_chd_arrangement_screen import sampled_pose, best_mount
from kit import LIMIT_DEG
from twin import Twin, CLEARANCE_M

SPEED = np.deg2rad(15.0)
REFLECTED = 0.2
FORCE = 10.0
DAMPING = 0.15


def velocity_terms(model, data, bias):
    n = model.nv
    eye = np.eye(n)

    def sample(unit):
        data.qvel[:] = SPEED * unit
        mujoco.mj_fwdVelocity(model, data)
        return data.qfrc_bias.copy() - bias

    diag = np.stack([sample(v) for v in eye])
    pairs = list(combinations(range(n), 2))
    cross = np.stack([sample(eye[i] + eye[j]) - diag[i] - diag[j] for i, j in pairs])
    return diag, cross, pairs


def torque(twin, q, v, a, gravity, force):
    m = twin.model
    m.opt.gravity[:] = gravity
    d = mujoco.MjData(m)
    d.qpos[:] = q
    d.qvel[:] = v
    mujoco.mj_forward(m, d)
    d.qacc[:] = a
    r = np.zeros(m.nv)
    mujoco.mj_rne(m, d, 1, r)
    jac = np.empty((3, m.nv))
    mujoco.mj_jac(m, d, jac, None, twin.load_point(d), m.body("flange").id)
    demand = r + m.dof_armature * a - d.qfrc_passive - jac.T @ force
    mass = np.empty((m.nv, m.nv))
    mujoco.mj_fullM(m, d, mass)
    np.testing.assert_allclose(
        demand, mass @ a + d.qfrc_bias - d.qfrc_passive - jac.T @ force, atol=1e-8
    )
    return demand, twin.clearance(d)


def run(stop_rate, reclocked=False):
    decel = np.deg2rad(stop_rate)
    folder = OUT / "reclocked" if reclocked else OUT
    layout = Fitted25.read(
        OUT / ("selected-clocks.json" if reclocked else "six-axis.json")
    )
    twin = Twin(layout)
    m = twin.model
    m.dof_armature[:] = REFLECTED
    assert np.allclose(m.dof_damping, DAMPING)
    data = mujoco.MjData(m)
    signs = np.asarray(list(product((-1.0, 1.0), repeat=m.nv)))
    V = SPEED * signs
    A = -decel * signs
    n_clear = 0
    records = {}
    sensitivities = {
        i: dict(peak_upper_nm=0.0, max_accel_deg_s2=1e10) for i in (0.2, 1.09, 2.0)
    }
    stat_g = []
    stat_force = []
    for q in sampled_pose(m.nv):
        data.qpos[:] = np.radians(q)
        data.qvel[:] = 0
        mujoco.mj_forward(m, data)
        if twin.clearance(data) < CLEARANCE_M:
            continue
        n_clear += 1
        bias = data.qfrc_bias.copy()
        gravity = (
            m.body_subtreemass[twin.output_ids, None]
            * 9.81
            * np.cross(data.xaxis, data.subtree_com[twin.output_ids] - data.xanchor)
        )
        np.testing.assert_allclose(gravity[:, 2], bias, atol=1e-8)
        jac = np.empty((3, m.nv))
        mass = np.empty((m.nv, m.nv))
        mujoco.mj_jac(m, data, jac, None, twin.load_point(data), m.body("flange").id)
        mujoco.mj_fullM(m, data, mass)
        tool = FORCE * np.linalg.norm(jac, axis=0)
        stat_g.append(gravity)
        stat_force.append(tool)
        diag, cross, pairs = velocity_terms(m, data, bias)
        corner_cross = np.column_stack([signs[:, i] * signs[:, j] for i, j in pairs])
        velocity = diag.sum(axis=0) + corner_cross @ cross
        inertial = A @ mass.T + velocity + DAMPING * V
        # Bound the entire instantaneous box, including non-corner velocities.
        dynamic_bound = (
            decel * np.abs(mass).sum(axis=1)
            + np.abs(diag).sum(axis=0)
            + np.abs(cross).sum(axis=0)
            + DAMPING * SPEED
        )
        for inertia, bound in sensitivities.items():
            inertia_rows = np.abs(mass + np.eye(m.nv) * (inertia - REFLECTED)).sum(
                axis=1
            )
            other = (
                np.linalg.norm(gravity, axis=1)
                + tool
                + np.abs(diag).sum(axis=0)
                + np.abs(cross).sum(axis=0)
                + DAMPING * SPEED
            )
            bound["peak_upper_nm"] = max(
                bound["peak_upper_nm"], float((other + decel * inertia_rows).max())
            )
            bound["max_accel_deg_s2"] = min(
                bound["max_accel_deg_s2"],
                float(np.rad2deg((126 - other) / inertia_rows).min()),
            )
        safe = np.all(
            np.abs(np.radians(q) + V * (SPEED / decel) / 2) <= np.radians(LIMIT_DEG),
            axis=1,
        )
        for orient, g in (
            ("upright", abs(bias)),
            ("any", np.linalg.norm(gravity, axis=1)),
        ):
            for mode, loads in (
                ("static", g + tool),
                ("dynamic_upper", g + tool + dynamic_bound),
            ):
                name = orient + "_" + mode
                i = int(np.argmax(loads))
                if name not in records or loads[i] > records[name]["nm"]:
                    records[name] = dict(
                        nm=float(loads[i]), joint=i + 1, pose_deg=q.tolist()
                    )
            demand = (
                np.abs(inertial + bias) if orient == "upright" else np.abs(inertial) + g
            ) + tool
            demand[~safe] = -np.inf
            j, i = np.unravel_index(np.argmax(demand), demand.shape)
            name = orient + "_powered_stop"
            if name in records and demand[j, i] <= records[name]["nm"]:
                continue
            sgn = 1.0 if inertial[j, i] >= 0 else -1.0
            grav = (
                np.array([0.0, 0.0, -9.81])
                if orient == "upright" or g[i] < 1e-9
                else -9.81 * sgn * gravity[i] / g[i]
            )
            total = inertial[j, i] - gravity[i] @ grav / 9.81
            F = (
                (-np.sign(total) * FORCE * jac[:, i] / np.linalg.norm(jac[:, i]))
                if tool[i] > 1e-9
                else np.zeros(3)
            )
            records[name] = dict(
                nm=float(demand[j, i]),
                joint=int(i + 1),
                pose_deg=q.tolist(),
                speed_rad_s=V[j].tolist(),
                accel_rad_s2=A[j].tolist(),
                gravity_m_s2=grav.tolist(),
                force_n=F.tolist(),
            )
    for key in ("upright_powered_stop", "any_powered_stop"):
        row = records[key]
        q = np.radians(row["pose_deg"])
        v = np.array(row["speed_rad_s"])
        a = np.array(row["accel_rad_s2"])
        g = np.asarray(row["gravity_m_s2"])
        force = np.asarray(row["force_n"])
        dt = SPEED / decel
        trace = []
        for t in np.linspace(0, dt, 85):
            tau, gap = torque(twin, q + t * v + 0.5 * t * t * a, v + t * a, a, g, force)
            assert gap >= CLEARANCE_M
            trace.append(dict(t=float(t), shaft_nm=tau.tolist(), gap_mm=1000 * gap))
        np.testing.assert_allclose(
            abs(trace[0]["shaft_nm"][row["joint"] - 1]), row["nm"], atol=1e-7
        )
        row["stop_trace"] = trace
        row["trace_max_nm"] = max(max(map(abs, p["shaft_nm"])) for p in trace)
    output = dict(
        assembly=layout.identity,
        mass_kg=float(m.body_mass.sum()),
        clear=n_clear,
        poses=len(sampled_pose(m.nv)),
        achieved_on_sample=records,
        orientation_minimax=best_mount(
            np.concatenate(stat_g), np.concatenate(stat_force)
        ),
        force_n=FORCE,
        reflected_kgm2=REFLECTED,
        inertia_sensitivity=sensitivities,
        speed_deg_s=15,
        decel_deg_s2=stop_rate,
        damping_nm_s_rad=DAMPING,
    )
    path = folder / ("loads.json" if stop_rate == 180 else f"loads-{stop_rate}.json")
    path.write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reclocked", action="store_true")
    a = cli.parse_args()
    for stop_rate in (180, 150):
        run(stop_rate, a.reclocked)
