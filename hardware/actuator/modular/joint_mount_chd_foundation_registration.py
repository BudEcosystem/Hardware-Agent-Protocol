"""Foundation movement from changed arm weight distribution after a home registration."""

import json

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from joint_mount_chd_precision import OUT
from joint_mount_chd_layout import installed_mass_scene
from twin import build


class HomeRegistration:
    def __init__(self, layout, foundation):
        self.model = mujoco.MjModel.from_xml_string(installed_mass_scene(build(layout)[0], layout))
        from joint_mount_chd_workcell_mount import INSTALLATION
        if (mount := INSTALLATION.get()) is not None:
            self.model.opt.gravity[:] = mount.gravity
        self.data = mujoco.MjData(self.model)
        self.foundation = foundation
        self.home = self.moment(np.zeros(layout.axes))
        self.max_flange_shift_mm = 0.0

    def moment(self, q):
        self.data.qpos[:] = q
        mujoco.mj_kinematics(self.model, self.data)
        first = self.model.body_mass @ self.data.xipos
        return np.cross(first, self.model.opt.gravity) * 1000  # N mm

    def motion(self, q, pose):
        # Gravity force and fixed fixture weights cancel between poses.
        # At a common point the change in bending moment is origin independent.
        dm = np.array([self.moment(angles) - self.home for angles in q])
        delta = np.zeros((len(q), 6))
        for datum, compliance in self.foundation:
            local = dm @ compliance[:, 3:].T
            delta += local
            delta[:, :3] += np.cross(local[:, 3:], pose[:, :3, 3] - datum[:3, 3])
        return delta

    def correct(self, q, pose, compliance, gears):
        twist = self.motion(q, pose)
        self.max_flange_shift_mm = max(
            self.max_flange_shift_mm, np.linalg.norm(twist[:, :3], axis=1).max()
        )
        rotation = Rotation.from_rotvec(twist[:, 3:]).as_matrix()
        changed = pose.copy()
        changed[:, :3, 3] += twist[:, :3]
        changed[:, :3, :3] = rotation @ pose[:, :3, :3]
        basis = np.zeros_like(compliance)
        basis[:, :3, :3] = basis[:, 3:, 3:] = rotation
        return changed, basis @ compliance @ basis.transpose(0, 2, 1), basis @ gears


def run():
    from joint_mount_chd_layout import CandidateLayout
    from joint_mount_chd_trial import foundation_matrices

    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    foundation = foundation_matrices()
    reg = HomeRegistration(layout, foundation)
    cases = json.loads((OUT / "static-loads.json").read_bytes())["cases"]
    q = np.deg2rad([r["target_deg"] for r in cases])
    poses = np.array([layout.frames(r["target_deg"])[1] for r in cases])
    rows = []
    for z in (25, 50):
        tips = poses.copy()
        tips[:, :3, 3] += z * poses[:, :3, 2]
        change = reg.motion(q, tips)
        for i, (v, p) in enumerate(zip(change, tips, strict=True)):
            # Independent wrench calculation from MuJoCo subtree COM and explicit
            # loads on each part, transported to the same inspection point.
            absolute = []
            for state in (np.zeros(layout.axes), q[i]):
                reg.data.qpos[:] = state
                mujoco.mj_forward(reg.model, reg.data)
                weight = reg.model.body_mass.sum() * reg.model.opt.gravity
                first_moment = np.cross(reg.data.subtree_com[0] * 1000, weight)
                np.testing.assert_allclose(first_moment, reg.moment(state), atol=1e-7)
                full = np.zeros(6)
                for datum, C in foundation:
                    origin = datum[:3, 3]
                    moment = np.cross(reg.data.subtree_com[0] * 1000 - origin, weight)
                    motion = C @ np.r_[weight, moment]
                    full += motion
                    full[:3] += np.cross(motion[3:], p[:3, 3] - origin)
                absolute.append(full)
            np.testing.assert_allclose(absolute[1] - absolute[0], v, atol=1e-10)
            rows.append(
                dict(
                    pose=i,
                    offset_mm=z,
                    gravity_shift_mm=float(np.linalg.norm(v[:3])),
                    lateral_mm=float(np.linalg.norm(p[:3, :2].T @ v[:3])),
                    tilt_deg=float(np.rad2deg(np.linalg.norm(v[3:]))),
                )
            )
    assert rows[0]["gravity_shift_mm"] < 1e-10
    info = dict(
        calibration_angles_deg=[0.0] * layout.axes,
        arm_mass_kg=reg.model.body_mass.sum(),
        peak_lateral=max(rows, key=lambda r: r["lateral_mm"]),
        peak_total=max(rows, key=lambda r: r["gravity_shift_mm"]),
        cases=rows,
    )
    (OUT / "foundation/registration.json").write_text(json.dumps(info, indent=2) + "\n")
    print(info["peak_total"], info["peak_lateral"])


if __name__ == "__main__":
    run()
