"""Screen noncontact approaches to four raised microscope pickup stations."""

import json
from itertools import product
from xml.etree import ElementTree as ET

import mujoco
import numpy as np
from scipy.optimize import least_squares

from joint_mount_chd25_layout import Fitted25, OUT
from joint_mount_chd25_mcp import FittedPlant, bearing_bounds
from kit import LIMIT_DEG, Layout, transform
from pickup_dimensions import STATIONS, HEIGHT, LENGTH, RADIUS
from pickup_rack import fixture_scene, LAYOUT
from twin import vec

DEST = OUT / "pickup"
STATION_RADIUS = 310.0
STATION_HEIGHT = 800.0


class PickupRack(FittedPlant):
    def build_scene(self, layout):
        xml, groups = super().build_scene(layout)
        root = ET.fromstring(xml)
        world = root.find("worldbody")
        stock = ET.fromstring(fixture_scene(Layout.read(LAYOUT))[0]).find("worldbody")
        for name, angle in STATIONS.items():
            rot = transform(roll_z=angle)[:3, :3]
            offset = (
                rot @ np.array([self.radius - RADIUS, 0, self.height - HEIGHT])
            ) / 1000
            orient = {}
            if self.overhead:
                # Flip around the radial arbor axis; the double-D interface is half-turn symmetric.
                axis = rot[:, 0]
                flip = 2 * np.outer(axis, axis) - np.eye(3)
                center = rot @ np.array([RADIUS, 0, HEIGHT]) / 1000
                offset += center - flip @ center
                orient["quat"] = vec(np.r_[0.0, axis])
            post = ET.SubElement(
                world, "body", name=name + "-station", pos=vec(offset), **orient
            )
            for geom in stock.findall("geom"):
                if geom.get("name", "").startswith(name + "-"):
                    post.append(geom)
            # Reserve a solid volume under each existing foot down to the bench.
            # The raised frame and physical attachments still require design.
            center = (
                rot @ np.array([RADIUS + 30, 0, -(self.height - HEIGHT) / 2]) / 1000
            )
            ET.SubElement(
                post,
                "geom",
                name=name + "-support-envelope",
                type="box",
                pos=vec(center),
                euler=f"0 0 {angle}",
                size=vec([0.045, 0.044, (self.height - HEIGHT) / 2000]),
                contype="0",
                conaffinity="0",
            )
        return ET.tostring(root, encoding="unicode"), groups

    def __init__(
        self, layout, radius=STATION_RADIUS, height=STATION_HEIGHT, overhead=False
    ):
        self.overhead = overhead
        self.radius = radius
        self.height = height
        super().__init__(layout)
        m = self.model
        fixtures = [
            g
            for g in range(m.ngeom)
            if any(m.geom(g).name.startswith(k + "-") for k in STATIONS)
        ]
        arm = [g for g in range(m.ngeom) if m.geom_bodyid[g] != 0 and g not in fixtures]
        pairs = np.array(list(product(arm, fixtures)))
        assert len(fixtures) == 24
        self.clearance_pairs = np.concatenate((self.clearance_pairs, pairs))
        self.clearance_radius_sq = np.r_[
            self.clearance_radius_sq,
            (m.geom_rbound[pairs[:, 0]] + m.geom_rbound[pairs[:, 1]] + 0.1 + 1e-10)
            ** 2,
        ]

    def closest(self, d):
        pairs = self.clearance_pairs
        xyz = d.geom_xpos[pairs[:, 0]] - d.geom_xpos[pairs[:, 1]]
        near = np.einsum("ij,ij->i", xyz, xyz) <= self.clearance_radius_sq
        return min(
            (
                mujoco.mj_geomDistance(self.model, d, int(i), int(j), 0.1, None),
                self.model.geom(int(i)).name,
                self.model.geom(int(j)).name,
            )
            for i, j in pairs[near]
        )


def target(angle, withdraw):
    return (
        transform(roll_z=angle)
        @ transform(x=STATION_RADIUS - LENGTH - withdraw, z=STATION_HEIGHT)
        @ transform(pitch=90)
    )


def solve_pose(plant, frame, seed):
    m = plant.model
    d = mujoco.MjData(m)
    site = m.site("tcp").id

    def rotation(q):
        d.qpos[:] = q
        mujoco.mj_kinematics(m, d)
        mujoco.mj_comPos(m, d)
        return d.site("tcp").xmat.reshape(3, 3)

    def fun(q):
        R = rotation(q)
        return np.r_[
            d.site("tcp").xpos - frame[:3, 3] / 1000,
            0.3 * (R - frame[:3, :3]).T.ravel(),
        ]

    def jac(q):
        R = rotation(q)
        linear = np.empty((3, m.nv))
        angular = linear.copy()
        mujoco.mj_jacSite(m, d, linear, angular, site)
        return np.vstack([linear, *[0.3 * np.cross(angular.T, axis).T for axis in R.T]])

    sol = least_squares(
        fun,
        np.deg2rad(seed),
        jac=jac,
        bounds=(-np.deg2rad(LIMIT_DEG), np.deg2rad(LIMIT_DEG)),
        gtol=1e-13,
        ftol=1e-13,
        xtol=1e-13,
    )
    if np.linalg.norm(fun(sol.x)) > 1e-7:
        raise ValueError("station pose did not converge")
    q = np.rad2deg(sol.x)
    np.testing.assert_allclose(plant.layout.frames(q)[1], frame, atol=1e-4)
    return q


def evaluate():
    plant = PickupRack(Fitted25.read(DEST / "assembly.json"))
    rows = {}
    for name, az in STATIONS.items():
        seed = np.array([az + 5, -23, -3, -48, -3, -25])
        q = solve_pose(plant, target(az, 25), seed)
        d = plant.state(q)
        gap, a, b = plant.closest(d)
        nose = plant.load_point(d) * 1000
        rows[name] = dict(
            pose_deg=q.tolist(),
            mouth_mm=nose.tolist(),
            gap_mm=1000 * gap,
            pair=[a, b],
            holding_nm=max(plant.holding_demands(d, 0)),
            tilt_nm=max(bearing_bounds(plant, d)[0]),
        )
    data = dict(
        station_radius_mm=STATION_RADIUS,
        station_height_mm=STATION_HEIGHT,
        withdraw_mm=25,
        stations=rows,
    )
    (DEST / "station-screen.json").write_text(json.dumps(data, indent=2) + "\n")
    return data
