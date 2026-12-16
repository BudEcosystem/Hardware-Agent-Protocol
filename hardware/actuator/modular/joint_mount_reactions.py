"""Instrument the two four-post cuts in each joint and sum rigid-body post reactions."""

from xml.etree import ElementTree as ET

import mujoco
import numpy as np

from kit import JOINT_MM
from twin import build, inertia
from seam_service_loads import ANGLES, shares

R = 0.068
XY = R * np.column_stack((np.cos(ANGLES), np.sin(ANGLES)))
CONTACT_Z = (0.025, 0.050)  # Includes payload datum, shaft land and mouth lip.


class Instrument:
    def __init__(self, layout):
        xml, _ = build(layout)
        root = ET.fromstring(xml)
        sensors = ET.SubElement(root, "sensor")
        props = layout.mount_properties
        self.modules = [
            i for i, (kind, _) in enumerate(layout.modules) if kind == "joint"
        ]
        fixed = props["fixed"]
        self.cuts = []
        for i in self.modules:
            joint = root.find(f".//body[@name='joint{i}']")
            output = joint.find(f"body[@name='output{i}']")
            joint.remove(output)
            joint.remove(joint.find("inertial"))
            rear = [n for n in fixed if n.startswith("rear-")]
            posts = [n for n in fixed if n.startswith("post-")]
            inertia(joint, rear, fixed)
            for end, z, parts, allowance in (
                ("rear", 0.010, posts, 0.0),
                (
                    "upper",
                    0.107,
                    [n for n in fixed if n not in rear + posts],
                    props["remaining_joint_allowance_kg"],
                ),
            ):
                name = f"{end}-{i + 1}"
                joint = ET.SubElement(joint, "body", name=name)
                inertia(joint, parts, fixed, allowance, (0, 0, JOINT_MM / 1000))
                ET.SubElement(joint, "site", name=name, pos=f"0 0 {z}")
                for kind in ("force", "torque"):
                    ET.SubElement(sensors, kind, site=name, name=name + "-" + kind)
                self.cuts.append(name)
            joint.append(output)
        self.model = mujoco.MjModel.from_xml_string(
            ET.tostring(root, encoding="unicode")
        )
        self.data = mujoco.MjData(self.model)
        self.sites = [self.model.site(n).id for n in self.cuts]
        self.flange = self.model.site("tcp").id

    def observe(self, q, v, a):
        d = self.data
        d.qpos[:] = q
        d.qvel[:] = v
        d.qacc[:] = a
        mujoco.mj_inverse(self.model, d)
        mujoco.mj_sensorAcc(self.model, d)
        # Sensors give the upstream structure's action on the downstream bodies.
        return -d.sensordata.reshape(-1, 6)

    def batch(self, states):
        ticks = len(states)
        reactions = np.empty((ticks, len(self.cuts), 6))
        lever = np.empty((ticks, len(self.cuts), 2, 3))
        inverse = np.empty((ticks, self.model.nv))
        arms = np.empty((ticks, 2, self.model.nv))
        d = self.data
        for k, (q, v, a) in enumerate(states):
            reactions[k] = self.observe(q, v, a)
            inverse[k] = d.qfrc_inverse
            rotation = d.site_xmat[self.flange].reshape(3, 3)
            contacts = (
                d.site_xpos[self.flange] + np.array(CONTACT_Z)[:, None] * rotation[:, 2]
            )
            lever[k] = np.einsum(
                "spj,sji->spi",
                contacts - d.site_xpos[self.sites, None],
                d.site_xmat[self.sites].reshape(-1, 3, 3),
            )
            # Unit joint-axis moment arm about each of the two tip force locations.
            arms[k] = np.linalg.norm(
                np.cross(d.xaxis, contacts[:, None] - d.xanchor), axis=-1
            )
        return reactions, lever, inverse, arms


def station_loads(wrench, lever, force_n, torque_nm):
    """Local axial extrema and conservative transverse bound across the whole contact segment."""
    nominal = shares(wrench[..., :3], wrench[..., 3:], radius_m=R)
    x, y = XY.T
    rx, ry, rz = (lever[..., i, None] for i in range(3))
    axial = np.sqrt(
        (rz**2 * (x * x + y * y)) / (4 * R**4)
        + (0.25 + (rx * x + ry * y) / (2 * R**2)) ** 2
    )
    axial = force_n * axial.max(axis=-2) + torque_nm / (2 * R)
    sx = 0.25 + y * ry / (4 * R**2)
    sy = -y * rx / (4 * R**2)
    tx = -x * ry / (4 * R**2)
    ty = 0.25 + x * rx / (4 * R**2)
    trace = sx * sx + sy * sy + tx * tx + ty * ty
    det = sx * ty - sy * tx
    norm = np.sqrt((trace + np.sqrt(np.maximum(0, trace * trace - 4 * det * det))) / 2)
    shear = force_n * norm.max(axis=-2) + torque_nm / (4 * R)
    return np.stack(
        (
            np.maximum(0, nominal[..., 2] + axial),
            np.maximum(0, axial - nominal[..., 2]),
            np.linalg.norm(nominal[..., :2], axis=-1) + shear,
        ),
        axis=-1,
    )
