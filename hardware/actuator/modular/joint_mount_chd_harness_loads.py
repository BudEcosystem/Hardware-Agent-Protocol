"""Static effect of four DC branches on the fitted CHD-20 pickup."""

import json
import math
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import mujoco
import numpy as np

from joint_mount_chd_mount_cone import (
    CandidateLayout,
    LAYOUT,
    OUT,
    coefficients,
    cone_demand,
    continuous_upper,
    digest,
    native_check,
    threshold,
)
from joint_mount_chd_terminal_bus import STUDY, routes
from joint_mount_chd_workcell_mount import InclinedMount
from kit import JOINT_MM, LINK_MM, ELBOW_MM
from twin import build, inertia, vec

DEST = STUDY / "terminals/mechanics"
FIELD = InclinedMount(2, 170).gravity
# offset is the local Y displacement of each supported span's centroid.
CASES = {
    "original": (0, 0, False),
    "extra": (0.060, 0.055, False),
    "opposite": (0.060, -0.055, False),
    "substitution": (0.060, 0.055, True),
    "double": (0.120, 0.055, False),
}


def spans(layout, branch, offset):
    for i, (kind, _) in enumerate(layout.modules[: branch.module_index + 1]):
        name = f"{kind}{i}"
        if kind == "elbow":
            r = ELBOW_MM / 1000
            yield (
                name,
                r * math.pi / 2,
                [r * (1 - 2 / math.pi), offset, r * 2 / math.pi],
            )
        else:
            if kind == "joint":
                yield name, 0.1, [0, offset, 0.132]
                length = 0.132 if i == branch.module_index else JOINT_MM / 1000
            else:
                length = LINK_MM / 1000
            yield name, length, [0, offset, length / 2]


def dressed_xml(xml, layout, branches, density, offset, substitute):
    root = ET.fromstring(xml)
    for b in branches:
        sections = list(spans(layout, b, offset))
        length = sum(length for _, length, _ in sections)
        np.testing.assert_allclose(length, b.one_way_m - 0.5, atol=1e-12)
        if substitute:
            props = layout.mount_properties
            remaining = props["remaining_joint_allowance_kg"] - length * density
            if remaining < 0:
                raise ValueError("branch exceeds the destination joint's reserve")
            housing = root.find(f".//body[@name='joint{b.module_index}']")
            housing.remove(housing.find("inertial"))
            inertia(
                housing,
                list(props["fixed"]),
                props["fixed"],
                remaining,
                (0, 0, JOINT_MM / 1000),
            )
        if density == 0:
            continue
        for j, (name, length, center) in enumerate(sections):
            housing = root.find(f".//body[@name='{name}']")
            child = ET.SubElement(housing, "body", name=f"dc-{b.joint}-{j}")
            # Central second moments of a uniform straight span or quadrant.
            covariance = np.zeros((3, 3))
            if name.startswith("elbow"):
                r2 = (ELBOW_MM / 1000) ** 2
                covariance[0, 0] = covariance[2, 2] = r2 * (0.5 - 4 / math.pi**2)
                covariance[0, 2] = covariance[2, 0] = r2 * (
                    4 / math.pi**2 - 1 / math.pi
                )
            elif length != 0.1:  # service loops are represented by their lumped mass
                covariance[2, 2] = length**2 / 12
            mass = length * density
            tensor = mass * ((covariance.trace() + 1e-6) * np.eye(3) - covariance)
            ET.SubElement(
                child,
                "inertial",
                pos=vec(center),
                mass=str(mass),
                fullinertia=vec(tensor[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]]),
            )
    return ET.tostring(root, encoding="unicode")


def plant_for(layout, branches, density, offset, substitute):
    xml = dressed_xml(build(layout)[0], layout, branches, density, offset, substitute)
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.gravity[:] = FIELD
    return SimpleNamespace(model=model, output_ids=model.jnt_bodyid.copy())


def gravity_trace(coeff, q):
    # Evaluate the fitted gravity vectors in blocks at the original 2 ms positions.
    values = np.empty_like(q)
    for start in range(0, len(q), 8192):
        block = q[start : start + 8192]
        b = np.stack((np.ones_like(block), np.cos(block), np.sin(block)), axis=-1)
        tensor = np.einsum("pi,pj,pk->pijk", b[:, 1], b[:, 2], b[:, 3]).reshape(-1, 27)
        lever = (tensor @ coeff[..., :3].reshape(27, 12)).reshape(-1, 4, 3)
        x, y, z = -FIELD / 9.81
        c, s = b[:, 0, 1:].T
        direction = np.column_stack((x * c + y * s, y * c - x * s, np.full_like(c, z)))
        values[start : start + len(block)] = np.einsum("pji,pi->pj", lever, direction)
    return values


def home_load(plant, angle_deg):
    model = plant.model
    gravity = model.opt.gravity.copy()
    try:
        model.opt.gravity[:] = InclinedMount(angle_deg, 90).gravity
        d = mujoco.MjData(model)
        mujoco.mj_forward(model, d)
        tcp = d.site("tcp")
        contact = tcp.xpos + 0.05 * tcp.xmat.reshape(3, 3)[:, 2]
        applied = np.zeros(4)
        mujoco.mj_applyFT(
            model,
            d,
            np.array([0.0, -10.0, 0.0]),
            np.zeros(3),
            contact,
            model.body("flange").id,
            applied,
        )
        return float(abs((d.qfrc_bias - applied)[0]))
    finally:
        model.opt.gravity[:] = gravity


def registered_response(plant, poses, depth, spec):
    model = plant.model
    data = mujoco.MjData(model)
    ids = plant.output_ids
    weight = model.body_subtreemass[ids, None] * FIELD
    twists, points, transverse = [], [], []
    for q in poses:
        data.qpos[:] = q
        mujoco.mj_kinematics(model, data)
        mujoco.mj_comPos(model, data)
        axis = data.xaxis
        bearing = data.xanchor + spec["bearing_z_mm"] * 0.001 * axis
        moment = np.cross(data.subtree_com[ids] - bearing, weight)
        axial = axis * np.sum(axis * moment, axis=1)[:, None]
        tilt = (moment - axial) / 125000
        twist = axial / spec["gear_nm_rad"]
        tcp = data.site("tcp")
        point = tcp.xpos + depth * tcp.xmat.reshape(3, 3)[:, 2]
        shift = np.cross(tilt, point - bearing) + np.cross(twist, point - data.xanchor)
        twists.append(np.r_[1000 * shift.sum(axis=0), (tilt + twist).sum(axis=0)])
        points.append(point.copy())
        transverse.append(moment - axial)
    twists, points = np.array(twists), np.array(points)
    # Apply one rigid home calibration, including the translation of a distant point.
    registered = twists - twists[0]
    registered[:, :3] -= 1000 * np.cross(twists[0, 3:], points - points[0])
    return registered, np.array(transverse)


def run():
    layout = CandidateLayout.read(LAYOUT)
    branches = routes(json.loads(LAYOUT.read_bytes()))
    paths = {s: STUDY / s / "ticks.npz" for s in ("inspection", "recovery")}
    paths["static"] = OUT / "static-loads.json"
    paths["layout"] = LAYOUT
    inputs = {s: np.load(paths[s])["position_rad"] for s in ("inspection", "recovery")}
    cases = json.loads(paths["static"].read_bytes())["cases"]
    poses = np.radians([c["target_deg"] for c in cases])
    np.testing.assert_array_equal(poses[0], np.zeros(4))
    result = dict(
        branch_m=[b.one_way_m for b in branches],
        supported_m=[b.one_way_m - 0.5 for b in branches],
        static_targets=len(poses),
        ticks={s: len(q) for s, q in inputs.items()},
        source_sha256={s: digest(p) for s, p in paths.items()},
        cases={},
    )
    reference = {}
    for name, (density, offset, substitute) in CASES.items():
        plant = plant_for(layout, branches, density, offset, substitute)
        bounds, residual = [], []
        case = dict(
            density_kg_m=density,
            local_span_offset_m=offset,
            deduct_from_destination_allowance=substitute,
            total_scene_mass_kg=float(plant.model.body_mass.sum()),
        )
        for depth in (25, 50):
            coeff = coefficients(plant, depth)
            residual.append(native_check(plant, coeff, depth))
            bounds.append(continuous_upper(coeff, 130)[0])
            position, bending = registered_response(
                plant, poses, depth / 1000, layout.mount_properties["simulated_motor"]
            )
            if name == "original":
                reference[depth] = (position, bending)
            delta = position - reference[depth][0]
            case[f"depth_{depth}_max_delta_position_mm"] = float(
                np.linalg.norm(delta[:, :3], axis=1).max()
            )
            case["max_root_delta_moment_nm"] = float(
                np.linalg.norm((bending - reference[depth][1])[:, 0], axis=1).max()
            )
        case["native_max_error_nm"] = max(residual)
        bound = np.maximum(*bounds)
        case["home_root_at_4p81deg_nm"] = home_load(plant, 4.81)
        case["all_pose_cone_deg"] = threshold(bound, 14, 10)[0]
        case["all_pose_demand_at_2deg_nm"] = cone_demand(bound, 2, 10).tolist()
        case["work_orders"] = {}
        for s, q in inputs.items():
            tau = gravity_trace(coeff, q)
            if name == "original":
                reference[s] = tau
            case["work_orders"][s] = dict(
                peak_abs_static_shaft_nm=np.abs(tau).max(axis=0).tolist(),
                max_abs_change_nm=np.abs(tau - reference[s]).max(axis=0).tolist(),
            )
        result["cases"][name] = case
        print(name, case["all_pose_cone_deg"], flush=True)
    return result


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST / "loads.json").write_text(
        json.dumps(run(), indent=2, allow_nan=False) + "\n"
    )
