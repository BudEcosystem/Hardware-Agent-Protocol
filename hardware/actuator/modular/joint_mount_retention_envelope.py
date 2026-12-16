"""Size joint holding loads for alternative base orientations at sampled arm poses."""

import argparse
from hashlib import sha256
from pathlib import Path

import mujoco
import numpy as np
from scipy.optimize import brentq

from joint_mount_brake_faults import OUT, BUILD, RUNS, cases, read, save
from joint_mount_reactions import CONTACT_Z
from kit import CONTINUOUS_NM, Layout
from twin import Twin, DT


def gravity_support(coeff, gravity, tilt):
    """Maximum |holding torque| over an azimuth-free cone of gravity directions."""
    g = np.linalg.norm(gravity)
    parallel = np.abs(coeff @ (gravity / g))
    perpendicular = np.linalg.norm(np.cross(coeff, gravity / g), axis=-1)
    angle = np.minimum(tilt, np.arctan2(perpendicular, parallel))
    return g * (parallel * np.cos(angle) + perpendicular * np.sin(angle))


def at_pose(twin, data, q, depths):
    data.qpos[:] = q
    mujoco.mj_kinematics(twin.model, data)
    mujoco.mj_comPos(twin.model, data)
    ids = twin.output_ids
    coeff = -twin.model.body_subtreemass[ids, None] * np.cross(
        data.xaxis, data.subtree_com[ids] - data.xanchor
    )
    tcp = data.site("tcp")
    points = tcp.xpos + depths[:, None] * tcp.xmat.reshape(3, 3)[:, 2]
    radius = np.linalg.norm(
        np.cross(data.xaxis, points[:, None, :] - data.xanchor), axis=2
    ).max(axis=0)
    return coeff, radius


def report(twin, poses, depths, couple, describe):
    state = mujoco.MjData(twin.model)
    coeff = np.empty((len(poses), twin.model.nv, 3))
    radius = np.empty(coeff.shape[:-1])
    for i, q in enumerate(poses):
        coeff[i], radius[i] = at_pose(twin, state, q, depths)
    process = 10 * radius + couple
    gravity = twin.model.opt.gravity.copy()
    rows = {}

    def envelope(tilt):
        return process + gravity_support(coeff, gravity, np.radians(tilt))

    # The existing static design gate allocates half the continuous 28 Nm per joint.
    limit = CONTINUOUS_NM / 2
    for tilt in (0, 5, 15, 30, 90):
        values = envelope(tilt)
        peaks = values.max(axis=0)
        k, j = np.unravel_index(values.argmax(), values.shape)
        data = twin.state(np.degrees(poses[k]))
        g = gravity / np.linalg.norm(gravity)
        c = coeff[k, j] if coeff[k, j] @ g >= 0 else -coeff[k, j]
        proj = c - (c @ g) * g
        theta = min(np.radians(tilt), np.arctan2(np.linalg.norm(proj), c @ g))
        direction = (
            g
            if np.linalg.norm(proj) < 1e-12
            else np.cos(theta) * g + np.sin(theta) * proj / np.linalg.norm(proj)
        )
        try:
            twin.model.opt.gravity[:] = np.linalg.norm(gravity) * direction
            data.qacc[:] = 0
            mujoco.mj_inverse(twin.model, data)
            meas = abs(data.qfrc_inverse[j]) + process[k, j]
            np.testing.assert_allclose(meas, peaks[j], atol=1e-8)
        finally:
            twin.model.opt.gravity[:] = gravity
        rows[str(tilt)] = dict(
            per_axis_nm=peaks.tolist(),
            poses_over_14=int((values.max(axis=1) > limit).sum()),
            limiting_joint=int(j + 1),
            where=describe(int(k)),
            limiting_q_deg=np.degrees(poses[k]).tolist(),
            limiting_gravity_m_s2=(direction * np.linalg.norm(gravity)).tolist(),
            inverse_check_nm=float(meas),
        )
    if rows["0"]["poses_over_14"]:
        boundary = None
    elif not rows["90"]["poses_over_14"]:
        boundary = 90.0
    else:
        boundary = brentq(lambda tilt: envelope(tilt).max() - limit, 0, 90, xtol=1e-6)
    return dict(
        samples=len(poses),
        layout=twin.layout.identity,
        depth_mm=(depths * 1000).tolist(),
        couple_nm=couple,
        tilt_at_14_nm_deg=boundary,
        by_tilt_deg=rows,
    )


def run(cache):
    results = {}
    for label, names in RUNS.items():
        for case in names:
            _, _, nom, layout, digest = cases(label, case)
            file = cache / f"{label}-{case}.npz"
            with np.load(file) as raw:
                offsets = raw["offsets"]
                poses = raw["states"].reshape(-1, 4, 4)[:, 0].copy()
                assert str(raw["source"]) == digest and float(raw["dt"]) == DT
                assert len(poses) == nom["source_ticks"] and np.array_equal(
                    np.diff(offsets), [m["nominal_ticks"] for m in nom["moves"]]
                )

            def describe(k):
                i = int(np.searchsorted(offsets, k, side="right") - 1)
                return dict(
                    operation=nom["moves"][i]["operation"], tick=int(k - offsets[i])
                )

            result = report(
                Twin(layout), poses, np.array(CONTACT_Z), nom["clutch_nm"], describe
            )
            results[f"{label}-{case}"] = dict(
                episode=digest,
                trace_sha256=sha256(file.read_bytes()).hexdigest(),
                **result,
            )
    layout = Layout.read(BUILD / "six-axis/layout.json")
    approach = read(BUILD / "six-axis/readback.json")
    assert approach["assembly"] == layout.identity
    q = np.radians([np.zeros(layout.axes), approach["pose_deg"]])
    results["six-axis"] = report(
        Twin(layout),
        q,
        np.array([layout.work_point_mm[2] / 1000]),
        0.0,
        lambda k: ("home", "leased approach")[k],
    )
    save(OUT / "orientation.json", results)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path)
    run(p.parse_args().cache)
