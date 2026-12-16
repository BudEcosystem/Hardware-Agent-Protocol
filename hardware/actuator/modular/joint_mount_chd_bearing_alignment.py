"""Check the linear bearing gravity error against finite rotations of all outboard masses."""

import json

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_layout import CandidateLayout, OUT, digest

DEST = OUT / "bearing-loads"


def finite_error(reg, q):
    m, d = reg.model, reg.data
    d.qpos[:] = q
    mujoco.mj_kinematics(m, d)
    delta = np.eye(4)
    for axis, output in enumerate(m.jnt_bodyid):
        desc = []
        for b in range(1, m.nbody):
            cur = b
            while cur and cur != output:
                cur = m.body_parentid[cur]
            if cur:
                desc.append(b)
        z = d.xaxis[axis]
        c = d.xanchor[axis] + z * reg.height_m
        weights = m.body_mass[desc, None] * m.opt.gravity
        moment = np.cross(d.xipos[desc] - c, weights).sum(axis=0)
        tilt = moment - z * np.dot(moment, z)
        if reg.compliance is None:
            rotation = tilt / reg.stiffness_nm_rad
        else:
            xy = d.xmat[m.body_parentid[output]].reshape(3, 3)[:, :2]
            # Principal springs independently rotate under their moment projections.
            rates, basis = np.linalg.eigh(np.asarray(reg.stiffness_nm_rad)[axis])
            axes = xy @ basis
            rotation = axes @ ((axes.T @ moment) / rates)
        R = Rotation.from_rotvec(rotation).as_matrix()
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = (np.eye(3) - R) @ (c * 1000)
        delta = delta @ T
    return delta


def run():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    src = OUT / "static-loads.json"
    q = np.deg2rad([r["target_deg"] for r in json.loads(src.read_text())["cases"]])
    assert len(q) == 155 and np.all(q[0] == 0)
    poses = np.array([layout.frames(np.degrees(a))[1] for a in q])
    report = {}
    for stiffness in (30000, 100000, 300000):
        reg = BearingRegistration(layout, (), stiffness)
        exact = np.array([finite_error(reg, a) for a in q])
        exact = np.linalg.inv(exact[0]) @ exact
        results = []
        for offset in (0, 25, 50):
            p = poses[:, :3, 3] + offset * poses[:, :3, 2]
            twist = reg.residual(q, p)
            finite = np.einsum("nij,nj->ni", exact[:, :3, :3], p) + exact[:, :3, 3] - p
            diff = np.linalg.norm(twist[:, :3] - finite, axis=1)
            adiff = np.linalg.norm(
                twist[:, 3:] - Rotation.from_matrix(exact[:, :3, :3]).as_rotvec(),
                axis=1,
            )
            assert np.abs(twist[0]).max() < 1e-10
            assert diff.max() < 0.02 and adiff.max() < 2e-5
            lateral = (
                twist[:, :3]
                - poses[:, :3, 2]
                * np.sum(poses[:, :3, 2] * twist[:, :3], axis=1)[:, None]
            )
            worst = np.linalg.norm(lateral, axis=1).argmax()
            results.append(
                dict(
                    offset_mm=offset,
                    max_shift_mm=float(np.linalg.norm(twist[:, :3], axis=1).max()),
                    max_lateral_mm=float(np.linalg.norm(lateral[worst])),
                    worst_lateral_pose=int(worst),
                    angles_deg=np.degrees(q[worst]).tolist(),
                    max_relative_rotation_deg=float(
                        np.degrees(np.linalg.norm(twist[:, 3:], axis=1)).max()
                    ),
                    finite_rotation_max_disagreement_mm=float(diff.max()),
                    finite_rotation_max_disagreement_rad=float(adiff.max()),
                )
            )
        report[str(stiffness)] = dict(
            home_absolute_twist_mm_rad=reg.home_deflection.tolist(), offsets=results
        )
    (DEST / "home-registration.json").write_text(
        json.dumps(
            dict(poses=len(q), input_sha256=digest(src), stiffness_cases=report),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
