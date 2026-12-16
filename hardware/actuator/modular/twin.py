"""MuJoCo twin built from the ordered modules and CAD mass properties."""

import argparse
import json
import math
from itertools import combinations
from xml.etree import ElementTree as ET

import mujoco
import numpy as np

from camera_cable import AxialCameraCable, GuidedCameraCable
from kit import (
    CLOSE_S,
    CONTINUOUS_NM,
    ELBOW_MM,
    EXITS,
    FACE_R,
    HOLDING_NM,
    JOINT_MM,
    LIMIT_DEG,
    Layout,
    LINK_MM,
    REFLECTED_KGM2,
    ROOT,
    transform,
)

GENERATED = ROOT / "generated"
DT = 0.002
STATORS = ("rear-plate", "mount-ring", "drive-envelope", "post-1", "post-2", "post-3", "post-4")
CLEARANCE_M = 0.003
TRAVEL_RATE = math.radians(15)
# FHA-17C guide tables 36.1 and 57.4, equations 56.4 and 57.1.
# Gravity-only sizing case at 15 rpm, 15,000 h and operating factor 1.2.
BEARING_EQUIVALENT_N = 10800 / (1.2 * (60 * 15 * 15000 / 1e6) ** (3 / 10))


def vec(values):
    return " ".join(f"{x:.12g}" for x in values)


def frame_attrs(frame):
    quat = np.empty(4)
    mujoco.mju_mat2Quat(quat, np.ascontiguousarray(frame[:3, :3]).ravel())
    return {"pos": vec(frame[:3, 3] * 0.001), "quat": vec(quat)}


def inertia(body, names, data, allowance=0.0, allowance_center=(0.0, 0.0, 0.0)):
    # Allocate cable, fastener and guard mass at the downstream end.
    if allowance:
        data = {
            **data,
            "installation": {
                "mass_kg": allowance,
                "center_m": allowance_center,
                "inertia_kgm2": np.zeros((3, 3)),
            },
        }
        names = [*names, "installation"]
    masses = np.array([data[n]["mass_kg"] for n in names])
    centers = np.array([data[n]["center_m"] for n in names])
    center = np.average(centers, axis=0, weights=masses)
    tensor = np.sum([data[n]["inertia_kgm2"] for n in names], axis=0)
    for m, r in zip(masses, centers - center):
        tensor += m * (np.dot(r, r) * np.eye(3) - np.outer(r, r))
    ET.SubElement(
        body,
        "inertial",
        mass=str(sum(masses)),
        pos=vec(center),
        fullinertia=vec(tensor[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]]),
    )


def build(layout, *, include_harness_mass=True):
    props = json.loads((GENERATED / "inertias.json").read_text())
    guided = {}
    if layout.guided_camera_deg_per_m:
        guided = json.loads((GENERATED / "guided-elbow/inertias.json").read_text())
        props.update(guided)
    root = ET.Element("mujoco", model="TriAct-" + layout.identity[:12])
    ET.SubElement(root, "compiler", angle="degree", fusestatic="false")
    ET.SubElement(root, "option", timestep=str(DT), integrator="implicitfast")
    world = ET.SubElement(root, "worldbody")
    ET.SubElement(world, "geom", name="table", type="plane", size="2 2 .02", rgba=".3 .36 .4 1")
    acts = ET.SubElement(root, "actuator")
    parent, previous_exit = world, np.eye(4)
    groups = []
    axis = 0
    for i, (part, clock) in enumerate(layout.modules):
        frame = previous_exit @ transform(roll_z=clock * 90)
        b = ET.SubElement(parent, "body", name=f"{part}{i}", **frame_attrs(frame))
        geoms = []

        def shape(kind, size_mm, xyz_mm, *, sideways=False):
            name = f"m{i}g{len(geoms)}"
            geoms.append(name)
            ET.SubElement(
                b,
                "geom",
                name=name,
                type=kind,
                size=vec(np.array(size_mm) * 0.001),
                pos=vec(np.array(xyz_mm) * 0.001),
                euler="0 90 0" if sideways else "0 0 0",
                contype="0",
                conaffinity="0",
            )

        if part == "joint":
            extra = layout.retainer if axis == 4 else None
            if layout.harness and include_harness_mass:
                c = layout.harness
                carrier = ET.SubElement(
                    b, "body", name=f"motor-harness-{axis}", euler=f"0 0 {90 * c['clocks'][axis]}"
                )
                fixed = {"support": c["carrier"]}
                for item in ("connector", "stowed"):
                    fixed[item] = dict(
                        mass_kg=c[item + "_kg"],
                        center_m=np.array(c[item + "_center_mm"]) / 1000,
                        inertia_kgm2=np.zeros((3, 3)),
                    )
                if extra:
                    fixed["carrier_delta"] = extra["carrier_delta"]
                inertia(carrier, list(fixed), fixed)
            axis += 1
            joint_props = {**props, **extra} if extra else props
            fixed_names = (*STATORS, "fixed_delta") if extra else STATORS
            mount = layout.mount_properties
            if mount:
                fixed_names = tuple(mount["fixed"])
                joint_props = {**mount["fixed"], **mount["moving"]}
            allowance = mount["remaining_joint_allowance_kg"] if mount else 0.35
            inertia(b, fixed_names, joint_props, allowance, (0, 0, JOINT_MM * 0.001))
            # Outer cage envelope also covers the unsupported spaces between posts.
            shape("cylinder", [76, (JOINT_MM - 10) / 2], [0, 0, (JOINT_MM - 10) / 2])
            b = ET.SubElement(b, "body", name=f"output{i}")
            moving = list(mount["moving"]) if mount else ["output-adapter", "joint-key"]
            if extra:
                moving.append("output_delta")
            inertia(b, moving, joint_props)
            ET.SubElement(
                b,
                "joint",
                name=f"axis{i}",
                axis="0 0 1",
                range=f"-{LIMIT_DEG} {LIMIT_DEG}",
                armature=str(
                    layout.joint_inertias[axis - 1].estimate_kgm2
                    if layout.joint_inertias
                    else REFLECTED_KGM2
                ),
                damping=".15",
                solimpfriction=".9999 .9999 .001",
                solreffriction=".004 1",
            )
            ET.SubElement(acts, "motor", joint=f"axis{i}", ctrlrange=f"-{CONTINUOUS_NM} {CONTINUOUS_NM}")
            shape("cylinder", [FACE_R, 5], [0, 0, JOINT_MM - 5])
        else:
            names = [*guided, "elbow-key"] if part == "elbow" and guided else [part, part + "-key"]
            inertia(b, names, props, 0.075, EXITS[part][:3, 3] * 0.001)
            shape("cylinder", [FACE_R, 5], [0, 0, 5])
            if part == "link":
                shape("cylinder", [22, LINK_MM / 2 - 10], [0, 0, LINK_MM / 2])
                shape("cylinder", [FACE_R, 5], [0, 0, LINK_MM - 5])
            else:
                shape("box", [20, 20, (ELBOW_MM + 10) / 2], [0, 0, (ELBOW_MM + 30) / 2])
                shape("box", [(ELBOW_MM - 10) / 2, 20, 20], [(ELBOW_MM - 10) / 2, 0, ELBOW_MM])
                shape("cylinder", [FACE_R, 5], [ELBOW_MM - 5, 0, ELBOW_MM], sideways=True)
        groups.append(geoms)
        parent, previous_exit = b, EXITS[part]
    tip = ET.SubElement(parent, "body", name="flange", **frame_attrs(previous_exit))
    ET.SubElement(tip, "site", name="tcp", size=".004")
    if layout.guided_camera_deg_per_m:
        # Combined tool mass and center of mass are specified by the payload. These
        # frictionless query envelopes only add the solids at the last mating face.
        for name, kind, size, z in (
            ("tool-fitting", "cylinder", [.048,.005], .005),
            ("tool-grip", "box", [.018,.014,.008], .018),
            ("tool-lead", "cylinder", [.00375,.018], .018),
        ):
            ET.SubElement(tip, "geom", name=name, type=kind, size=vec(size),
                          pos=vec([0,0,z]), mass="0", contype="0", conaffinity="0")
    if layout.head:
        inertia(tip, ["head"], {"head": layout.head["properties"]})
        ET.SubElement(tip, "site", name="sensor", size=".001", pos=vec([0,0,layout.head["sensor_z_mm"]/1000]))
        for name, bounds in layout.head["bounds_mm"].items():
            low, high = np.asarray(bounds) * .001
            ET.SubElement(tip, "geom", name="head-"+name, type="box", size=vec((high-low)/2),
                          pos=vec((high+low)/2), mass="0", contype="0", conaffinity="0")
    elif layout.rigid_tool:
        tool = layout.rigid_tool
        tip = ET.SubElement(tip, "body", name="rigid_end_tool", euler=f"0 0 {90*tool.clock_quarters}")
        ET.SubElement(tip, "inertial", mass=str(layout.payload_kg), pos=vec(np.asarray(tool.center_mm)/1000),
                      fullinertia=vec(tool.inertia_kgm2))
        ET.SubElement(tip, "site", name="work_point", size=".001", pos=vec(np.asarray(tool.work_point_mm)/1000))
        for index, box in enumerate(tool.boxes):
            low, high = np.asarray(box).reshape(2,3)/1000
            ET.SubElement(tip, "geom", name=f"rigid-tool-{index}", type="box", size=vec((high-low)/2),
                          pos=vec((low+high)/2), mass="0", contype="0", conaffinity="0")
    elif layout.payload_kg:
        ET.SubElement(
            tip,
            "geom",
            name="payload",
            type="sphere",
            size=".02",
            mass=str(layout.payload_kg),
            pos=vec([0, 0, layout.payload_offset_mm * 0.001]),
            contype="0",
            conaffinity="0",
        )
    return ET.tostring(root, encoding="unicode"), groups


class Twin:
    continuous_torque_limit_nm = CONTINUOUS_NM
    travel_rate_rad_s = TRAVEL_RATE
    minimum_sensor_ramp_s = 1.25
    reference_transport = None
    build_scene = staticmethod(build)

    def __init__(self, layout, *, tool_force_n=None, axial_camera_cable=False, holding_force_radius_n=0.0):
        layout = layout.compiled_snapshot()
        self.layout = layout
        self.camera_cable = AxialCameraCable.for_layout(layout) if axial_camera_cable else None
        if layout.guided_camera_deg_per_m:
            self.camera_cable = GuidedCameraCable.for_layout(layout)
        self.tool_force_n = np.array((0.0, 0.0, 0.0) if tool_force_n is None else tool_force_n, dtype=float)
        if self.tool_force_n.shape != (3,) or not np.isfinite(self.tool_force_n).all():
            raise ValueError("provide three finite world-frame tool force components in N")
        self.tool_force_n.setflags(write=False)
        self.holding_force_radius_n = float(holding_force_radius_n)
        if not np.isfinite(self.holding_force_radius_n) or self.holding_force_radius_n < 0:
            raise ValueError("holding force radius must be finite and nonnegative in N")
        self.loaded = bool(np.any(self.tool_force_n))
        xml, groups = self.build_scene(layout)
        self.model = mujoco.MjModel.from_xml_string(xml)
        self.output_ids = np.array(
            [
                self.model.body(f"output{i}").id
                for i, (part, _) in enumerate(layout.modules)
                if part == "joint"
            ]
        )
        self.output_weights = self.model.body_subtreemass[self.output_ids, None] * self.model.opt.gravity
        ids = [[self.model.geom(g).id for g in group] for group in groups]
        self.pairs = [
            (a, b) for i, j in combinations(range(len(ids)), 2) if j > i + 1 for a in ids[i] for b in ids[j]
        ]
        table = self.model.geom("table").id
        self.pairs.extend((table, g) for group in ids[1:] for g in group)
        if layout.guided_camera_deg_per_m:
            for name in ("tool-fitting","tool-grip","tool-lead"):
                fixture = self.model.geom(name).id
                self.pairs.extend((g,fixture) for group in ids[:-1] for g in group)
                self.pairs.append((table, fixture))
        if layout.head:
            for name in layout.head["bounds_mm"]:
                geom = self.model.geom("head-"+name).id
                # All added metal begins 10 mm outside the flange. Check the last module too.
                self.pairs.extend((other,geom) for group in ids for other in group)
                self.pairs.append((table,geom))
        elif layout.rigid_tool:
            for index in range(len(layout.rigid_tool.boxes)):
                geom = self.model.geom(f"rigid-tool-{index}").id
                # Only the designated mounting pad mates with the last output face.
                for group in ids:
                    self.pairs.extend((other,geom) for other in group if index or other != ids[-1][-1])
                self.pairs.append((table, geom))
        elif layout.payload_kg:
            load = self.model.geom("payload").id
            self.pairs.extend((g, load) for group in ids[:-1] for g in group)
            self.pairs.append((table, load))

        self.clearance_pairs = np.asarray(self.pairs, dtype=int).reshape(-1, 2)
        a, b = self.clearance_pairs.T
        bounding = self.model.geom_rbound
        # MuJoCo's infinite table plane has no finite bounding sphere.
        self.clearance_radius_sq = np.where(
            (a == table) | (b == table), np.inf, (bounding[a] + bounding[b] + 0.1 + 1e-10)**2
        )

    def state(self, degrees):
        self.layout.frames(degrees)
        d = mujoco.MjData(self.model)
        d.qpos[:] = np.radians(degrees)
        mujoco.mj_forward(self.model, d)
        return d

    def held_state(self, degrees):
        d = self.state(degrees)
        if self.loaded:
            d.qfrc_applied[:] = self.applied_tool_torque(d)
        d.ctrl[:] = d.qfrc_bias - d.qfrc_applied
        mujoco.mj_forward(self.model, d)
        return d

    def clearance(self, d):
        a, b = self.clearance_pairs.T
        delta = d.geom_xpos[a] - d.geom_xpos[b]
        nearby = np.einsum("ij,ij->i", delta, delta) <= self.clearance_radius_sq
        return min((mujoco.mj_geomDistance(self.model, d, int(x), int(y), 0.1, None)
                    for x, y in self.clearance_pairs[nearby].tolist()), default=0.1)

    def load_point(self, d):
        tip = d.site("tcp")
        return tip.xpos + tip.xmat.reshape(3, 3) @ np.asarray(self.layout.work_point_mm) / 1000

    def world_wrench(self, d):
        """Actual process force and free couple about the current load point."""
        return self.tool_force_n, np.zeros(3)

    def applied_tool_torque(self, d):
        load, couple = self.world_wrench(d)
        force = np.zeros(self.model.nv)
        mujoco.mj_applyFT(
            self.model, d, load, couple,
            self.load_point(d), self.model.body("flange").id, force,
        )
        return force

    def holding_demands(self, static, cable_reaction):
        """Maximum static output torque per axis over a world-frame ball of tool forces."""
        jac = np.empty((3, self.layout.axes))
        mujoco.mj_jac(self.model, static, jac, None, self.load_point(static), self.model.body("flange").id)
        nominal = static.qfrc_bias - cable_reaction - jac.T @ self.tool_force_n
        return np.abs(nominal) + self.holding_force_radius_n * np.linalg.norm(jac, axis=0)

    def check_holding_demands(self, demands):
        axis = int(np.argmax(demands))
        if demands[axis] > self.continuous_torque_limit_nm / 2:
            raise ValueError(
                f"J{axis + 1} static holding demand {demands[axis]:.6f} Nm exceeds "
                f"{self.continuous_torque_limit_nm / 2:g} Nm for the configured {self.holding_force_radius_n:g} N force radius"
            )

    def pose_holding_demands(self, angles):
        static = self.state(angles)
        reaction = 0.0
        if self.layout.harness:
            from motor_harness import RouteMonitor

            route = RouteMonitor(self.layout, self.tool_force_n)
            reaction = route.reaction(np.asarray(angles), force=True)
        return self.holding_demands(static, reaction)

    def screen(self, d, static):
        if not np.all(np.isfinite(d.qpos)) or np.any(np.abs(d.qpos) > math.radians(LIMIT_DEG) + 1e-9):
            raise ValueError("model exceeded its joint travel")
        if self.camera_cable:
            self.camera_cable.check_angles(np.degrees(d.qpos))
            if max(abs(v) for v in self.camera_cable.twists(np.degrees(d.qvel))) > self.camera_cable.speed_deg_s:
                raise ValueError("camera cable exceeds its installed speed allowance")
            if max(abs(v) for v in self.camera_cable.twists(np.degrees(d.qacc))) > self.camera_cable.accel_deg_s2:
                raise ValueError("camera cable exceeds its installed acceleration allowance")
        if self.clearance(d) < CLEARANCE_M:
            raise ValueError("insufficient modeled module or table clearance")
        # A stationary inverse dynamics evaluation isolates gravity from velocity effects.
        static.qpos[:] = d.qpos
        mujoco.mj_forward(self.model, static)
        holding = static.qfrc_bias
        if self.loaded:
            holding = holding - self.applied_tool_torque(static)
        if max(abs(holding)) > self.continuous_torque_limit_nm / 2:
            reason = "gravity and tool force exceed" if self.loaded else "gravity load exceeds"
            raise ValueError(f"{reason} the 2x design allowance")
        self.check_bearings(static)

    def check_bearings(self, static):
        axial, radial, tilt, equivalent = self.bearing_load_bounds(static)
        if not np.any((equivalent > BEARING_EQUIVALENT_N) | (tilt > 188) | (axial > 4180) | (radial > 2801)):
            return
        for demand, limit, name, unit in (
            (equivalent, BEARING_EQUIVALENT_N, "equivalent load", "N"),
            (tilt, 188, "tilting moment", "Nm"),
            (axial, 4180, "axial load", "N"),
            (radial, 2801, "radial load", "N"),
        ):
            axis = int(np.argmax(demand))
            if demand[axis] > limit:
                raise ValueError(
                    f"J{axis + 1} exceeds the output bearing sizing envelope: "
                    f"{name} bound {demand[axis]:.6f} {unit}, limit {limit:.6f} {unit}"
                )

    def bearing_load_bounds(self, static):
        """Per-bearing static bounds over the configured ball of tool forces."""
        axes = static.xmat[self.output_ids].reshape(-1, 3, 3)[:, :, 2]
        # Bearing center is 17 mm behind the commercial output face at module Z150.
        centers = static.xpos[self.output_ids] + 0.133 * axes
        moment = np.cross(static.subtree_com[self.output_ids] - centers, self.output_weights)
        forces = self.output_weights
        radius = self.holding_force_radius_n
        if self.loaded:
            load, couple = self.world_wrench(static)
            if radius and not np.array_equal(load, self.tool_force_n):
                # A fixture may resolve a pose-dependent wrench from separate loads.
                # Enclose that resultant as well as the specified nominal force ball.
                radius = max(radius, float(np.linalg.norm(load - self.tool_force_n)))
                load = self.tool_force_n
            moment += np.cross(self.load_point(static) - centers, load) + couple
            forces = forces + load
        axial = np.sum(forces * axes, axis=1)
        radial = np.linalg.norm(forces - axial[:, None] * axes, axis=1)
        tilt = np.linalg.norm(moment - np.sum(moment * axes, axis=1)[:, None] * axes, axis=1)
        axial = abs(axial)
        transverse = radial + 2 * tilt / 0.077
        if radius:
            lever = self.load_point(static) - centers
            along = np.sum(lever * axes, axis=1)
            across = np.linalg.norm(lever - along[:, None] * axes, axis=1)
            # Split the same disturbance into radial and axial components.
            # Their squared magnitudes sum to at most radius squared.
            radial_gain = 1 + 2 * np.abs(along) / 0.077
            axial_gain = 2 * across / 0.077
            low = transverse + 0.45 * axial + radius * np.hypot(radial_gain, axial_gain + 0.45)
            high = 0.67 * (transverse + axial + radius * np.hypot(radial_gain, axial_gain + 1))
            equivalent = np.maximum(low, high)
            return axial + radius, radial + radius, tilt + radius * np.hypot(along, across), equivalent
        equivalent = np.where(
            axial <= 1.5 * transverse, transverse + 0.45 * axial, 0.67 * (transverse + axial)
        )
        return axial, radial, tilt, equivalent

    def solve_flange(self, initial, position_mm, quaternion):
        return self.solve_pose(initial,position_mm,quaternion,"tcp")

    def solve_pose(self, initial, position_mm, quaternion, site_name):
        """Bounded local inverse kinematics. The subsequent motion screen checks the actual path."""
        goal = np.asarray(position_mm, dtype=float) * 0.001
        quat = np.asarray(quaternion, dtype=float)
        if (
            goal.shape != (3,)
            or not np.all(np.isfinite(goal))
            or quat.shape != (4,)
            or not np.isfinite(quat).all()
            or abs(np.linalg.norm(quat) - 1.0) > 1e-6
        ):
            raise ValueError("supply three finite coordinates and a unit wxyz quaternion")
        d = self.state(initial)
        translation = np.zeros((3, self.layout.axes))
        rotation = np.zeros_like(translation)
        site = self.model.site(site_name).id
        distance_tol, angle_tol = (1e-6,1e-5) if site_name == "sensor" else (.0001,.0005)
        for _ in range(120):
            xyz_error = goal - d.site_xpos[site]
            orientation = d.site_xmat[site].reshape(3, 3)
            current_q, local_error = np.empty(4), np.empty(3)
            mujoco.mju_mat2Quat(current_q, orientation.ravel())
            mujoco.mju_subQuat(local_error, quat, current_q)
            if np.linalg.norm(xyz_error) < distance_tol and np.linalg.norm(local_error) < angle_tol:
                return np.degrees(d.qpos).tolist()
            mujoco.mj_jacSite(self.model, d, translation, rotation, site)
            jac = np.vstack([translation, rotation])
            delta = np.linalg.lstsq(
                np.vstack([jac, 0.002 * np.eye(self.layout.axes)]),
                np.r_[xyz_error, orientation @ local_error, np.zeros(self.layout.axes)],
                rcond=None,
            )[0]
            delta *= min(1.0, 0.08 / max(np.linalg.norm(delta), 1e-12))
            d.qpos[:] = np.clip(d.qpos + delta, -math.radians(LIMIT_DEG), math.radians(LIMIT_DEG))
            mujoco.mj_forward(self.model, d)
        raise ValueError("target pose has no solution within the local travel search")

    def sensor_effort(self, data, acceleration):
        effort = np.empty(self.model.nv)
        mujoco.mj_mulM(self.model, data, effort, acceleration)
        return effort + data.qfrc_bias - data.qfrc_passive - data.qfrc_applied

    def move(
        self,
        initial,
        target,
        interrupted=None,
        *,
        samples=None,
        sensor_tracking=False,
        sensor_segment=None,
        holding_record=None,
        settling=None,
    ):
        """Dry-run the entire motion on a private state before publishing its result."""
        self.layout.frames(target)
        d = self.held_state(initial)
        static = mujoco.MjData(self.model)
        self.screen(d, static)
        if samples is not None:
            samples.append((np.degrees(d.qpos).tolist(), np.degrees(d.qvel)))
        if sensor_segment is not None:
            end_mm, tolerance_um = sensor_segment
            if not np.isfinite(tolerance_um) or tolerance_um < 0:
                raise ValueError("sensor path tolerance must be finite and nonnegative")
            origin_m = d.site("sensor").xpos.copy()
            segment_m = np.asarray(end_mm, dtype=float) * 0.001 - origin_m
            length_sq = segment_m @ segment_m
        route = None
        if self.layout.harness:
            from motor_harness import RouteMonitor

            route = RouteMonitor(
                self.layout,
                self.tool_force_n,
                sample_step_deg=0.25 if sensor_tracking else 1.0,
            )
            route.chord_check(target)
        start, finish = np.radians(initial), np.radians(target)
        reaction = 0.0
        if self.holding_force_radius_n:
            if route:
                reaction = route.reaction(np.degrees(d.qpos), force=True)
            peak_holding = self.holding_demands(static, reaction)
            self.check_holding_demands(peak_holding)
        travel_s = max(0.3, 1.5 * max(abs(finish - start)) / self.travel_rate_rad_s)
        if self.camera_cable:
            self.camera_cable.check_angles(target)
            travel_s = max(travel_s, self.camera_cable.minimum_time(finish - start))
        if sensor_tracking:
            # The quintic has a peak slope of 1.875, versus 1.5 for the cubic
            # used to size travel_s. The same duration increase covers acceleration.
            floor = self.minimum_sensor_ramp_s if settling is None else settling.ramp_floor_s
            travel_s = max(floor, travel_s * 1.25)
        settle_s = 2.0 if self.camera_cable else 1.0
        steps = math.ceil((travel_s + settle_s) / DT)
        received = None
        if sensor_tracking and self.reference_transport is not None:
            received = self.reference_transport.references(start, finish, travel_s, steps, DT)
        for step in range(steps):
            if interrupted is not None and interrupted.is_set():
                raise InterruptedError("trajectory evaluation interrupted")
            u = min(step * DT / travel_s, 1.0)
            if self.loaded or route:
                d.qfrc_applied[:] = self.applied_tool_torque(d) if self.loaded else 0.0
                if route:
                    # Bounded-load preflight already sampled this pose at the previous step.
                    if not self.holding_force_radius_n:
                        reaction = route.reaction(np.degrees(d.qpos))
                    d.qfrc_applied[:] += reaction
            if sensor_tracking:
                # Coordinate the joints in acceleration space. Independent torque
                # gains let axes of different reflected inertia drift out of phase.
                if received is None:
                    delta = finish - start
                    goal = start + delta * u**3 * (10 - 15 * u + 6 * u * u)
                    speed = delta * 30 * u * u * (1 - u) ** 2 / travel_s
                    accel = delta * 60 * u * (1 - u) * (1 - 2 * u) / travel_s**2
                else:
                    goal, speed, accel = received[step]
                requested = accel + 100 * (goal - d.qpos) + 20 * (speed - d.qvel)
                effort = self.sensor_effort(d, requested)
            else:
                goal = start + (finish - start) * (3 * u * u - 2 * u * u * u)
                speed = (finish - start) * (6 * u - 6 * u * u) / travel_s
                if self.camera_cable:
                    speed = 0.0
                effort = (
                    d.qfrc_bias
                    + 180 * (goal - d.qpos)
                    + 45 * (speed - d.qvel)
                    - d.qfrc_applied
                )
            if max(abs(effort)) > self.continuous_torque_limit_nm:
                raise ValueError("trajectory exceeds continuous drive torque")
            d.ctrl[:] = effort
            mujoco.mj_step(self.model, d)
            mujoco.mj_forward(self.model, d)
            self.screen(d, static)
            if self.holding_force_radius_n:
                if route:
                    reaction = route.reaction(np.degrees(d.qpos))
                demands = self.holding_demands(static, reaction)
                self.check_holding_demands(demands)
                np.maximum(peak_holding, demands, out=peak_holding)
            if sensor_segment is not None:
                offset = d.site("sensor").xpos - origin_m
                fraction = (
                    np.clip(offset @ segment_m / length_sq, 0.0, 1.0)
                    if length_sq
                    else 0.0
                )
                deviation_um = np.linalg.norm(offset - fraction * segment_m) * 1e6
                if deviation_um > tolerance_um:
                    raise ValueError(
                        f"sensor path deviation {deviation_um:.3f} µm exceeds {tolerance_um:g} µm"
                    )
            if samples is not None:
                samples.append((np.degrees(d.qpos).tolist(), np.degrees(d.qvel)))
            if settling is not None and settling.observe(d, finish, u >= 1.0, DT):
                break
        else:
            if settling is not None:
                raise ValueError("installed mechanism did not sustain standstill")
        if max(abs(d.qpos - finish)) > math.radians(0.1) or max(
            abs(d.qvel)
        ) > math.radians(0.1):
            raise ValueError("drive did not settle")
        if route:
            reaction = route.reaction(np.degrees(d.qpos), force=True)
            if self.holding_force_radius_n:
                demands = self.holding_demands(static, reaction)
                self.check_holding_demands(demands)
                np.maximum(peak_holding, demands, out=peak_holding)
        if holding_record is not None and self.holding_force_radius_n:
            holding_record.update(end_nm=demands.tolist(), peak_nm=peak_holding.tolist())
        return d

    def cut(self, initial, velocity_deg_s=0.0, *, brake_available=True, close_s=CLOSE_S,
            brake_torque_nm=HOLDING_NM, horizon_s=0.8, trace=False):
        """Remove motor torque and integrate coast, finite brake friction and installed cable reactions."""
        from power_cut import simulate
        return simulate(self, initial, velocity_deg_s, brake_available=brake_available,
                        close_s=close_s, brake_torque_nm=brake_torque_nm, horizon_s=horizon_s, trace=trace)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check a motion on a custom TriAct layout")
    parser.add_argument("layout")
    parser.add_argument(
        "--from-deg", type=float, nargs="+", help="starting at rest; defaults to fixture zero"
    )
    parser.add_argument("--to-deg", type=float, nargs="+", required=True)
    parser.add_argument("--axial-camera-cable", action="store_true")
    parser.add_argument("--tool-force-n", type=float, nargs=3, metavar=("FX", "FY", "FZ"))
    args = parser.parse_args()
    layout = Layout.read(args.layout)
    try:
        sim = Twin(layout, tool_force_n=args.tool_force_n, axial_camera_cable=args.axial_camera_cable)
        end = sim.move(args.from_deg or [0.0] * layout.axes, args.to_deg)
    except ValueError as exc:
        parser.exit(1, f"Motion refused: {exc}\n")
    print(
        json.dumps(
            {
                "assembly": layout.identity,
                "evidence": "simulated",
                "positions_deg": np.degrees(end.qpos).tolist(),
                "flange_mm": (1000 * end.site("tcp").xpos).tolist(),
                "gravity_torques_nm": sim.state(np.degrees(end.qpos)).qfrc_bias.tolist(),
                "applied_world_force_n": sim.tool_force_n.tolist(),
                "applied_tool_torques_nm": sim.applied_tool_torque(end).tolist(),
            },
            indent=2,
        )
    )
