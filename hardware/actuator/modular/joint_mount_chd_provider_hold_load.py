"""Calculate modeled powered holding demand at the endpoint actually read after inference loss."""

import mujoco
import numpy as np
from joint_mount_chd_trial import candidate_scene
from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT
from joint_mount_chd_workcell_mount import InclinedMount


def holding_load(live, readback, mount):
    layout = CandidateLayout.read(LAYOUT)
    if (
        live["assembly"] != layout.identity
        or readback["endpoint"]["net_arm_endpoint"] != "same_endpoint"
    ):
        raise ValueError("holding calculation needs a reconciled arm endpoint")
    xml, _ = candidate_scene(layout, live["station_angles_deg"])
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.gravity[:] = InclinedMount(
        mount["inclination_deg"], mount["azimuth_deg"]
    ).gravity
    data = mujoco.MjData(model)
    pose = np.deg2rad(readback["after"]["value"])

    def sample(q):
        data.qpos[:] = q
        mujoco.mj_forward(model, data)
        site = data.site("tcp")
        z = site.xmat.reshape(3, 3)[:, 2]
        points = site.xpos + np.array([[0.025], [0.050]]) * z
        potential = -model.body_mass @ (data.xipos @ model.opt.gravity)
        return potential, points

    # Independent finite differences of potential energy and contact point position.
    gradient = []
    tool_derivatives = []
    h = 1e-5
    for ei in np.eye(model.nv):
        e1, p1 = sample(pose + ei * h)
        e0, p0 = sample(pose - ei * h)
        gradient.append((e1 - e0) / (2 * h))
        tool_derivatives.append((p1 - p0) / (2 * h))
    _, points = sample(pose)
    nominal = data.qfrc_bias.copy()
    np.testing.assert_allclose(gradient, nominal, atol=2e-7, rtol=0)
    jac = np.empty((3, model.nv))
    bounds = []
    for i, point in enumerate(points):
        mujoco.mj_jac(model, data, jac, None, point, model.body("flange").id)
        np.testing.assert_allclose(
            jac, np.asarray(tool_derivatives)[:, i, :].T, atol=2e-8, rtol=0
        )
        bounds.append(abs(nominal) + 10 * np.linalg.norm(jac, axis=0))
    worst = np.max(bounds, axis=0)
    return dict(
        observed_joint_deg=readback["after"]["value"],
        nominal_gravity_nm=nominal.tolist(),
        joint_max_static_nm=worst.tolist(),
        limiting_joint=int(np.argmax(worst)) + 1,
        within_14_nm_static_guard=bool(max(worst) <= 14),
        continuous_powered_hold_examples=[
            dict(
                seconds=sec,
                nominal_squared_torque_integral_nm2_s=(sec * nominal**2).tolist(),
            )
            for sec in (60, 600)
        ],
        contact_plane_interval_mm=[25, 50],
        force_radius_n=10,
        scope="Fixed reconciled joint pose and applied-force ball. Guide preload, cable loads, drive electrical losses and temperature are outside this calculation.",
    )
