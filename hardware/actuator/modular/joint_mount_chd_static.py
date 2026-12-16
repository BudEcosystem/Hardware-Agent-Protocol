"""Compare reference and CHD gravity loads at every commissioned pickup target."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET
import mujoco
import numpy as np
from kit import Layout
from twin import build

BASE = Path(__file__).resolve().parent / "generated/post-mount"
OUT = BASE / "chd-20"
MOTOR_KG = 1.1
MOTOR_MID_M = 0.1365 - 0.0969 / 2
# Conservative distance of any point inside the full housing cylinder from its center.
MOTOR_RADIUS_M = float(np.hypot(0.0969 / 2, 0.073 / 2))


def chd_model(layout, xml, geometry):
    root = ET.fromstring(xml)
    entries = geometry["machined_and_fastener_parts"]
    fixed, moving = [], []
    for n, part in entries.items():
        group = moving if n.startswith("rotor-") or n == "joint-key" else fixed
        group.append((part["mass_kg"], np.array(part["cg_mm"]) / 1000))
    fixed.append((MOTOR_KG, [0, 0, MOTOR_MID_M]))
    reserve = layout.mount_properties["remaining_joint_allowance_kg"]
    fixed.append((reserve, [0, 0, 0.160]))
    for i, (kind, _) in enumerate(layout.modules):
        if kind != "joint":
            continue
        for n, rows in ((f"joint{i}", fixed), (f"output{i}", moving)):
            node = root.find(f".//body[@name='{n}']/inertial")
            mass, points = zip(*rows)
            node.set("mass", str(sum(mass)))
            node.set(
                "pos", " ".join(map(str, np.average(points, weights=mass, axis=0)))
            )
            # This is a strictly static calculation. Inertial tensors and armature
            # have no effect at zero angular velocity and acceleration.
    return mujoco.MjModel.from_xml_string(
        ET.tostring(root, encoding="unicode")
    ), reserve


def bearing_bounds(model, data, contacts):
    ids = model.jnt_bodyid
    axes = data.xmat[ids].reshape(-1, 3, 3)[:, :, 2]
    origin = data.xpos[ids]
    mass = model.body_subtreemass[ids, None]
    g = model.opt.gravity
    cases = []
    for bearing_z in (0.0396, 0.1365):
        center = origin + bearing_z * axes
        max_lever = np.linalg.norm(contacts[:, None, :] - center, axis=2).max(axis=0)
        moment = np.cross(data.subtree_com[ids] - center, mass * g)
        for own_rotating_kg in (0, MOTOR_KG):
            m = moment + np.cross((MOTOR_MID_M - bearing_z) * axes, own_rotating_kg * g)
            tilt = m - axes * np.sum(m * axes, axis=1)[:, None]
            uncertain_mass = (
                np.arange(len(ids) - 1, -1, -1) * MOTOR_KG + own_rotating_kg
            )
            reach_error = uncertain_mass * np.linalg.norm(g) * MOTOR_RADIUS_M
            cases.append(np.linalg.norm(tilt, axis=1) + 10 * max_lever + reach_error)
    # For fixed mass split the moment is affine in bearing Z. For fixed bearing
    # Z it is affine in mass split. The norm bound peaks at the interval corners.
    return np.max(cases, axis=0).tolist()


def evaluate(model, targets, *, chd=False):
    data = mujoco.MjData(model)
    jac = np.empty((3, model.nv))
    g = model.opt.gravity
    mass = model.body_mass.sum()
    rows = []
    for angles in targets:
        data.qpos[:] = np.radians(angles)
        mujoco.mj_forward(model, data)
        first = (model.body_mass[:, None] * data.xipos).sum(axis=0)
        moment = np.linalg.norm(np.cross(first, g)[:2])
        flange = data.site("tcp")
        contacts = (
            flange.xpos + np.array([[0.025], [0.05]]) * flange.xmat.reshape(3, 3)[:, 2]
        )
        torque = []
        for p in contacts:
            mujoco.mj_jac(model, data, jac, None, p, model.site("tcp").bodyid.item())
            torque.append(abs(data.qfrc_bias) + 10 * np.linalg.norm(jac, axis=0))
        rows.append(
            dict(
                gravity_root_nm=moment,
                loaded_root_bound_nm=moment
                + 10 * np.linalg.norm(contacts, axis=1).max(),
                joint_gravity_nm=data.qfrc_bias.tolist(),
                loaded_joint_bound_nm=np.max(torque, axis=0).tolist(),
            )
        )
        if chd:
            rows[-1]["bearing_tilt_bound_nm"] = bearing_bounds(model, data, contacts)
    return dict(
        mass_kg=float(mass),
        max_gravity_root_nm=max(r["gravity_root_nm"] for r in rows),
        max_loaded_root_bound_nm=max(r["loaded_root_bound_nm"] for r in rows),
        max_loaded_joint_bound_nm=np.max(
            [r["loaded_joint_bound_nm"] for r in rows], axis=0
        ).tolist(),
    ), rows


def run():
    layout = Layout.read(BASE / "layout.json")
    prior = json.loads((BASE / "positioning/acceptance.json").read_bytes())
    assert prior["layout"] == layout.identity
    targets = [[0] * layout.axes] + [r["target_deg"] for r in prior["moves_detail"]]
    xml, _ = build(layout)
    ref = mujoco.MjModel.from_xml_string(xml)
    a, _ = evaluate(ref, targets)
    geometry = json.loads((OUT / "geometry.json").read_bytes())
    model, reserve = chd_model(layout, xml, geometry)
    b, rows = evaluate(model, targets, chd=True)
    # Reproduce the independently archived base reaction, not merely its trend.
    assert abs(a["max_gravity_root_nm"] - 95.38) < 0.01
    assert abs(a["max_loaded_root_bound_nm"] - 104.20) < 0.01
    n = layout.axes
    extra = MOTOR_KG * np.linalg.norm(model.opt.gravity) * MOTOR_RADIUS_M
    bounds = dict(
        root_nm=b["max_loaded_root_bound_nm"] + n * extra,
        joints_nm=(
            np.array(b["max_loaded_joint_bound_nm"]) + np.arange(n, 0, -1) * extra
        ).tolist(),
        bearing_tilt_nm=np.max(
            [r["bearing_tilt_bound_nm"] for r in rows], axis=0
        ).tolist(),
    )
    output = dict(
        poses=len(rows),
        layout_reference=layout.identity,
        reference=a,
        chd_centered=b,
        chd_motor_cg_envelope_bounds=bounds,
        preserved_allowance_kg_per_joint=reserve,
        assumed_motor_midpoint_m=MOTOR_MID_M,
        motor_centroid_radius_bound_m=MOTOR_RADIUS_M,
        cases=[dict(target_deg=q, **r) for q, r in zip(targets, rows, strict=True)],
    )
    (OUT / "static-loads.json").write_text(json.dumps(output, indent=2) + "\n")
    print({k: v for k, v in output.items() if k != "cases"})


if __name__ == "__main__":
    run()
