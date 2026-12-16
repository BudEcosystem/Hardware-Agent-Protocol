"""Small-angle bearing deformation from self-weight after one measured base-to-TCP home pose."""

import mujoco
import numpy as np

from joint_mount_chd_foundation_registration import HomeRegistration


def transverse_compliance(stiffness, axes):
    """For directional inputs, return housing-axis compliance in rad/(N·m)."""
    K = np.asarray(stiffness, dtype=float)
    if K.ndim == 0:
        if not np.isfinite(K) or K <= 0:
            raise ValueError("bearing tilt stiffness must be positive and finite")
        return None
    if (
        K.shape != (axes, 2, 2)
        or not np.isfinite(K).all()
        or not np.allclose(K, K.transpose(0, 2, 1), atol=1e-10, rtol=1e-12)
    ):
        raise ValueError("one symmetric transverse stiffness matrix per joint required")
    if np.linalg.eigvalsh(K).min() <= 0:
        raise ValueError("bearing tilt stiffness must be positive definite")
    return np.linalg.inv(K)


class BearingRegistration(HomeRegistration):
    def __init__(self, layout, foundation, stiffness_nm_rad):
        super().__init__(layout, foundation)
        self.compliance = transverse_compliance(stiffness_nm_rad, layout.axes)
        self.stiffness_nm_rad = stiffness_nm_rad
        self.height_m = (
            layout.mount_properties["simulated_motor"]["bearing_z_mm"] / 1000
        )
        self.max_bearing_shift_mm = 0.0
        self.data.qpos[:] = 0
        mujoco.mj_kinematics(self.model, self.data)
        self.home_flange_mm = self.data.site("tcp").xpos.copy() * 1000
        self.home_deflection = self.absolute(
            np.zeros((1, layout.axes)), self.home_flange_mm[None]
        )[0]

    def absolute(self, q, flange_mm):
        ids = self.model.jnt_bodyid
        d = self.data
        weight = self.model.body_subtreemass[ids, None] * self.model.opt.gravity
        centers = np.empty((len(q), len(ids), 3))
        tilts = np.empty_like(centers)
        for k, angles in enumerate(q):
            d.qpos[:] = angles
            mujoco.mj_kinematics(self.model, d)
            mujoco.mj_comPos(self.model, d)
            axis = d.xaxis
            centers[k] = d.xanchor + self.height_m * axis
            moment = np.cross(d.subtree_com[ids] - centers[k], weight)
            if self.compliance is None:
                tilts[k] = (
                    moment - axis * np.sum(axis * moment, axis=1)[:, None]
                ) / self.stiffness_nm_rad
            else:
                housing_xy = d.xmat[self.model.body_parentid[ids]].reshape(-1, 3, 3)[
                    :, :, :2
                ]
                local_moment = housing_xy.transpose(0, 2, 1) @ moment[:, :, None]
                tilts[k] = (housing_xy @ self.compliance @ local_moment)[:, :, 0]
        shift = np.cross(tilts, flange_mm[:, None] - centers * 1000).sum(axis=1)
        return np.c_[shift, tilts.sum(axis=1)]

    def residual(self, q, flange_mm):
        twist = self.absolute(q, flange_mm) - self.home_deflection
        # A single externally measured rigid transform fixes the home flange. Its
        # rotation also translates another point at a lever from that home flange.
        twist[:, :3] -= np.cross(
            self.home_deflection[3:], flange_mm - self.home_flange_mm
        )
        return twist

    def motion(self, q, pose):
        sag = self.residual(q, pose[:, :3, 3])
        self.max_bearing_shift_mm = max(
            self.max_bearing_shift_mm, float(np.linalg.norm(sag[:, :3], axis=1).max())
        )
        return super().motion(q, pose) + sag
