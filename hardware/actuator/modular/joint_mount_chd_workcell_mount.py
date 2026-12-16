"""Installation gravity and a bounded contact load for the simulated microscope rack."""

from contextvars import ContextVar
from dataclasses import dataclass, field

import mujoco
import numpy as np

INSTALLATION = ContextVar("triact_workcell_mount", default=None)


@dataclass
class InclinedMount:
    inclination_deg: float
    azimuth_deg: float
    evaluations: int = 0
    peak: dict = field(default_factory=dict)
    refusal: dict = field(default_factory=dict)

    def __post_init__(self):
        if not (0 <= self.inclination_deg <= 90 and np.isfinite(self.azimuth_deg)):
            raise ValueError("invalid installed inclination or azimuth")

    @property
    def gravity(self):
        t, a = np.deg2rad([self.inclination_deg, self.azimuth_deg])
        return -9.81 * np.array(
            [np.sin(t) * np.cos(a), np.sin(t) * np.sin(a), np.cos(t)]
        )

    def configure(self, plant):
        if plant.layout.axes != 4 or plant.layout.harness or plant.loaded:
            raise ValueError(
                "this work order requires the fitted four-axis pickup and zero nominal force"
            )
        plant.model.opt.gravity[:] = self.gravity
        plant.output_weights = (
            plant.model.body_subtreemass[plant.output_ids, None] * self.gravity
        )
        plant.holding_force_radius_n = 10.0
        self.weights = plant.model.body_subtreemass[plant.output_ids]

    def demands(self, plant, static, reaction):
        tcp = static.site("tcp")
        axis = tcp.xmat.reshape(3, 3)[:, 2]
        levers = np.stack(
            [
                np.cross(static.xaxis, tcp.xpos + depth * axis - static.xanchor)
                for depth in (0.025, 0.05)
            ]
        )
        loads = abs(
            static.qfrc_bias - reaction
        ) + plant.holding_force_radius_n * np.linalg.norm(levers, axis=2)
        i, j = np.unravel_index(loads.argmax(), loads.shape)
        peak = float(loads[i, j])
        self.evaluations += 1
        if peak > self.peak.get("nm", 0):
            self.peak = dict(
                nm=peak,
                joint=int(j) + 1,
                contact_mm=(25, 50)[i],
                pose_deg=np.degrees(static.qpos).tolist(),
            )
        if peak > plant.continuous_torque_limit_nm / 2 and not self.refusal:
            self.refusal = dict(
                nm=peak,
                joint=int(j) + 1,
                contact_mm=(25, 50)[i],
                pose_deg=np.degrees(static.qpos).tolist(),
            )
        return loads.max(axis=0)

    def gravity_torques(self, plant, q):
        # Subtree first moments include the rotor, adapters, payload and fixtures
        # attached to moving bodies. q holds the load-side samples in radians.
        d = mujoco.MjData(plant.model)
        result = np.empty_like(q)
        for i, angles in enumerate(q):
            d.qpos[:] = angles
            mujoco.mj_kinematics(plant.model, d)
            mujoco.mj_comPos(plant.model, d)
            arm = d.subtree_com[plant.output_ids] - d.xanchor
            result[i] = self.weights * (np.cross(d.xaxis, arm) @ self.gravity)
        return result
