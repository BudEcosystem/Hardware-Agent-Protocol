"""Compare the original and catalog harness on identical recorded arm and stop states."""

import json
import mujoco
import numpy as np
from joint_mount_chd_cable_spans import CLAMP
from joint_mount_chd_roboflex import DEST
from joint_mount_chd_roboflex_trial import (
    CatalogMount,
    GuidedMount,
    INSTALLATION,
    compiled,
)
from joint_mount_chd_cabinet_park_loads import endpoint_load


def model_for(cls):
    mount = cls(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35,
    )
    token = INSTALLATION.set(mount)
    try:
        return compiled(mount)
    finally:
        INSTALLATION.reset(token)


def static_components(model, angles):
    data = mujoco.MjData(model)
    body = model.jnt_bodyid
    tcp = model.site("tcp").id
    out = []
    for q in np.array_split(angles, (len(angles) + 2047) // 2048):
        n = len(q)
        centers = np.empty((n, 4, 3))
        axes = np.empty_like(centers)
        anchors = np.empty_like(centers)
        points = np.empty((n, 2, 3))
        for i, pose in enumerate(q):
            data.qpos[:] = pose
            mujoco.mj_kinematics(model, data)
            mujoco.mj_comPos(model, data)
            centers[i] = data.subtree_com[body]
            axes[i] = data.xaxis
            anchors[i] = data.xanchor
            points[i] = (
                data.site_xpos[tcp]
                + np.array([[0.025], [0.050]]) * data.site_xmat[tcp].reshape(3, 3)[:, 2]
            )
        grav = (
            -np.sum(axes * np.cross(centers - anchors, model.opt.gravity), axis=2)
            * model.body_subtreemass[body]
        )
        lever = np.linalg.norm(
            np.cross(axes[:, None], points[:, :, None] - anchors[:, None]), axis=3
        ).max(axis=1)
        out.append((grav, 10 * lever))
    return tuple(np.concatenate(v) for v in zip(*out))


def envelope(model, angles):
    gravity, force = static_components(model, angles)
    return abs(gravity + model.jnt_stiffness * (angles - model.qpos_spring)) + force


def run():
    trace = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    q, index = np.unique(trace, axis=0, return_index=True)
    loads = []
    summary = {}
    for name, cls in [("reference", GuidedMount), ("helu_25469", CatalogMount)]:
        model = model_for(cls)
        result = envelope(model, q)
        loads.append(result)
        row, j = np.unravel_index(np.argmax(result), result.shape)
        independent = endpoint_load(
            model, mujoco.MjData(model), np.rad2deg(q[row]).tolist()
        )
        np.testing.assert_allclose(
            independent["max_over_10n_force_nm"], result[row], atol=1e-7
        )
        summary[name] = dict(
            per_axis_peak_nm=result.max(0).tolist(),
            limiting_tick=int(index[row]),
            axis=int(j + 1),
            margin_to_14_nm=float(14 - result[row, j]),
            whole_plant_body_mass_kg=float(model.body_mass.sum()),
            moving_cable_allowance_kg=sum(
                float(model.body_mass[i])
                for i in range(model.nbody)
                if model.body(i).name.startswith("dc-")
            ),
        )
    delta = loads[1] - loads[0]
    summary.update(
        states=len(trace),
        different_poses=len(q),
        largest_increase_nm=delta.max(0).tolist(),
        largest_decrease_nm=delta.min(0).tolist(),
    )
    (DEST / "paired-loads.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    run()
