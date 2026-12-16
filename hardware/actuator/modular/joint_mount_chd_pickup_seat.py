"""Bound per-screw preload for equal-stiffness contact patches at the pickup mounting face."""

import json
import mujoco
import numpy as np
from joint_mount_chd_cable_spans import CLAMP
from joint_mount_chd_pickup_mount import PickupMount, PROPERTIES, properties
from joint_mount_chd_roboflex_loads import model_for

R = 0.040
PHI = (np.arange(4) + 0.5) * np.pi / 2
XY = R * np.column_stack([np.cos(PHI), np.sin(PHI)])
DIRECTIONS = np.column_stack(
    [np.cos(np.arange(64) * np.pi / 32), np.sin(np.arange(64) * np.pi / 32)]
)


def shares(force, moment, xy):
    x, y = xy
    normal = force[..., 2] / 4 + (moment[..., 0] * y - moment[..., 1] * x) / (2 * R**2)
    shear = force[..., :2] / 4 + moment[..., 2, None] * np.array([-y, x]) / (4 * R**2)
    return normal, shear


def loads(model, q, v, a):
    d = mujoco.MjData(model)
    idx = model.body("flange").id
    assert np.isclose(model.body_subtreemass[idx], model.body_mass[idx])
    w = np.empty((len(q), 6))
    for i in range(len(q)):
        d.qpos[:] = q[i]
        d.qvel[:] = v[i]
        d.qacc[:] = a[i]
        mujoco.mj_inverse(model, d)
        mujoco.mj_rnePostConstraint(model, d)
        f = -d.cfrc_int[idx, 3:]
        torque = -d.cfrc_int[idx, :3] + np.cross(
            d.subtree_com[model.body_rootid[idx]] - d.xpos[idx], f
        )
        rot = d.xmat[idx].reshape(3, 3)
        w[i, :3] = f @ rot
        w[i, 3:] = torque @ rot
    return w


def independent(model, q, v, a):
    d = mujoco.MjData(model)
    idx = model.body("flange").id
    inertia = np.array(properties()["inertia_kgm2"])
    mass = model.body_mass[idx]

    def momentum(h):
        d.qpos[:] = q + h * v + h * h * a / 2
        d.qvel[:] = v + h * a
        mujoco.mj_forward(model, d)
        lin = np.empty((3, 4))
        rot = np.empty((3, 4))
        mujoco.mj_jacBodyCom(model, d, lin, rot, idx)
        r = d.xmat[idx].reshape(3, 3)
        return np.r_[mass * (lin @ d.qvel), r @ inertia @ r.T @ (rot @ d.qvel)]

    h = 1e-5
    derivative = (momentum(h) - momentum(-h)) / (2 * h)
    momentum(0)
    force = mass * model.opt.gravity - derivative[:3]
    torque = np.cross(d.xipos[idx] - d.xpos[idx], force) - derivative[3:]
    basis = d.xmat[idx].reshape(3, 3)
    return np.r_[force @ basis, torque @ basis]


def bound(w, mu):
    # Discrete tangent directions enclose the norm when divided by cos(pi/N).
    # The exact supremum over the 10 N ball is the norm of its linear coefficient.
    best = {}
    for side, factor in [("lower", 1), ("upper", 1 / np.cos(np.pi / len(DIRECTIONS)))]:
        peak = -np.inf
        for i, xy in enumerate(XY):
            normal, shear = shares(w[:, :3], w[:, 3:], xy)
            d = DIRECTIONS * (factor / mu)
            yaw = d @ np.array([-xy[1], xy[0]]) / (4 * R**2)
            for offset in (0.025, 0.050):
                c = np.column_stack(
                    [d / 4 - offset * xy / (2 * R**2), np.full(len(d), 0.25)]
                )
                extra = 10 * np.linalg.norm(c, axis=1) + 0.004 * abs(yaw)
                for start in range(0, len(w), 8192):
                    support = (
                        normal[start : start + 8192, None]
                        + shear[start : start + 8192] @ d.T
                        + extra
                    )
                    t, j = np.unravel_index(support.argmax(), support.shape)
                    if support[t, j] > peak:
                        peak = float(support[t, j])
                        tick = start + int(t)
                        best[side] = dict(
                            preload_n=peak,
                            tick=tick,
                            patch=i + 1,
                            offset_m=offset,
                            sideforce_n=(10 * c[j] / np.linalg.norm(c[j])).tolist(),
                            couple_nm=float(0.004 * np.sign(yaw[j])),
                        )
    b = best["lower"]
    extra = np.array(b["sideforce_n"])
    f = w[b["tick"], :3] + extra
    m = (
        w[b["tick"], 3:]
        + np.cross([0, 0, b["offset_m"]], extra)
        + [0, 0, b["couple_nm"]]
    )
    points = np.column_stack([XY, np.zeros(4)])
    patch = np.array(
        [np.r_[shear, normal] for normal, shear in (shares(f, m, xy) for xy in XY)]
    )
    np.testing.assert_allclose(patch.sum(0), f, atol=1e-8)
    np.testing.assert_allclose(np.cross(points, patch).sum(0), m, atol=1e-8)
    exact = patch[:, 2] + np.linalg.norm(patch[:, :2], axis=1) / mu
    assert (
        best["lower"]["preload_n"] - 1e-8
        <= exact.max()
        <= best["upper"]["preload_n"] + 1e-8
    )
    best["witness_required_n"] = float(exact.max())
    return best


def run():
    model = model_for(PickupMount)
    with np.load(CLAMP / "bench-motion/traces.npz") as z:
        q, v, a = [z[k] for k in ("q", "v", "a")]
    w = loads(model, q, v, a)
    results = {}
    checked = set(range(0, len(q), 7333))
    for mu in (0.10, 0.15, 0.20):
        b = bound(w, mu)
        results[str(mu)] = b
        checked.update(b[k]["tick"] for k in ("lower", "upper"))
    errors = [max(abs(w[t] - independent(model, q[t], v[t], a[t]))) for t in checked]
    assert max(errors) < 1e-6
    result = dict(
        states=len(w),
        force_limit_n=10,
        tool_couple_limit_nm=0.004,
        patch_xy_m=XY.tolist(),
        independent_wrench_checks=len(errors),
        maximum_wrench_discrepancy=float(max(errors)),
        friction=results,
    )
    (PROPERTIES.parent / "pickup-seat.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
