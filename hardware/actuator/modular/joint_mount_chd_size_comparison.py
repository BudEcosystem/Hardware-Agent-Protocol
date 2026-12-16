"""Static six-axis catalog comparison at fixed CHD-20 datums and cage geometry."""

from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property

import mujoco
import numpy as np

from joint_mount_chd_arrangement_screen import DEST, sampled_pose
from joint_mount_chd_layout import CandidateLayout
from joint_mount_chd_tilt_bench import write_json
from kit import Layout, ROOT
from twin import CLEARANCE_M, Twin


@dataclass(frozen=True)
class SizeSensitivity(CandidateLayout):
    drive_kg: float = 1.1

    @cached_property
    def mount_properties(self):
        properties = deepcopy(super().mount_properties)
        for group, part in (
            ("fixed", "CHD-housing-envelope"),
            ("moving", "CHD-rotor-envelope"),
        ):
            body = properties[group][part]
            factor = self.drive_kg / 1.1
            body["mass_kg"] *= factor
            body["inertia_kgm2"] = (np.asarray(body["inertia_kgm2"]) * factor).tolist()
        return properties


def screen(mass):
    spec = Layout.read(ROOT / "layouts/six-axis.json")
    layout = SizeSensitivity(
        spec.modules,
        spec.payload_kg,
        spec.payload_offset_mm,
        joint_mount="TA90-A/CHD20-simulation-13000",
        drive_kg=mass,
    )
    twin = Twin(layout)
    model = twin.model
    G = np.linalg.norm(model.opt.gravity)
    data = mujoco.MjData(model)
    axes = twin.output_ids
    limits = {}
    count = 0
    for q in sampled_pose(layout.axes):
        data.qpos[:] = np.radians(q)
        mujoco.mj_forward(model, data)
        if twin.clearance(data) < CLEARANCE_M:
            continue
        count += 1
        moments = (
            G
            * model.body_subtreemass[axes, None]
            * np.cross(data.xaxis, data.subtree_com[axes] - data.xanchor)
        )
        np.testing.assert_allclose(data.qfrc_bias, moments[:, 2], atol=1e-8, rtol=0)
        jac = np.empty((3, model.nv))
        mujoco.mj_jac(
            model, data, jac, None, twin.load_point(data), model.body("flange").id
        )
        tool = 10 * np.linalg.norm(jac, axis=0)
        for key, gravity in (
            ("upright", abs(moments[:, 2])),
            ("wall", np.linalg.norm(moments[:, :2], axis=1)),
            ("any", np.linalg.norm(moments, axis=1)),
        ):
            v = gravity + tool
            i = int(v.argmax())
            if key not in limits or v[i] > limits[key]["torque_nm"]:
                limits[key] = dict(
                    torque_nm=float(v[i]), axis=i + 1, pose_deg=q.tolist()
                )
    return dict(
        drive_kg=mass,
        assembly_kg=float(model.body_mass.sum()),
        clearance_screened=count,
        largest=limits,
    )


if __name__ == "__main__":
    import json

    sizes = {size: screen(mass) for size, mass in ((17, 0.8), (20, 1.1), (25, 1.7))}
    ref = json.loads((DEST / "arrangements.json").read_bytes())["six-axis"]
    for k in ("upright", "wall", "any"):
        np.testing.assert_allclose(
            sizes[20]["largest"][k]["torque_nm"],
            ref["worst"][k]["demand_nm"],
            rtol=0,
            atol=1e-7,
        )
    assert all(s["clearance_screened"] == ref["clear"] for s in sizes.values())
    write_json(
        DEST / "catalog-mass-screen.json",
        dict(
            catalog="https://docs.nmotion.in/hardware/actuators/naxis-chd-actuators",
            assumptions="Six identical drives. Scale published bare mass at the existing CHD-20 housing and rotor centroids. Preserve adapters, cage, payload and work point. Apply gravity and a 10 N tool force. Size-specific fit, brake, dynamics and thermal performance require separate evidence.",
            sizes=sizes,
            continuous_ratings_nm={"17": [24, 46], "20": [34, 58], "25": [65, 126]},
        ),
    )
