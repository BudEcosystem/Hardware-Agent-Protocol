"""Check the rest-position search by summing installed subtree moments about each hinge."""

import mujoco
import numpy as np
from joint_mount_chd_routed_inspection import compiled_digest
from pickup_rack import target


def check(model, plan, live):
    assert live["station_angles_deg"]["light"] == plan["light_azimuth_deg"]
    assert compiled_digest(model) == plan["compiled_sha256"]
    data = mujoco.MjData(model)
    ids = model.jnt_bodyid

    def moments(az):
        q = np.deg2rad(target(az, seated=False, roll=0))
        assert np.all(q >= model.jnt_range[:, 0]) and np.all(q <= model.jnt_range[:, 1])
        data.qpos[:] = q
        mujoco.mj_kinematics(model, data)
        mujoco.mj_comPos(model, data)
        lever = data.subtree_com[ids] - data.xanchor
        grav = -model.body_subtreemass[ids] * (
            np.cross(data.xaxis, lever) @ model.opt.gravity
        )
        effort = grav + model.jnt_stiffness * (q - model.qpos_spring)
        tcp = data.site("tcp")
        points = tcp.xpos + np.array([[0.025], [0.050]]) * tcp.xmat.reshape(3, 3)[:, 2]
        radii = np.linalg.norm(
            np.cross(data.xaxis, points[:, None, :] - data.xanchor), axis=2
        )
        return effort, float(np.max(abs(effort) + 10 * radii))

    samples = np.arange(0, plan["light_azimuth_deg"] + 0.001, 0.025)
    feasible = []
    captured = plan["candidates"]
    for i, az in enumerate(samples):
        effort, limit = moments(az)
        value = float(effort @ effort)
        if limit <= 14:
            feasible.append((value, az))
        if i % 10 == 0:
            rec = captured[i // 10]
            np.testing.assert_allclose(rec["rest_torque_nm"], effort, atol=2e-7, rtol=0)
            np.testing.assert_allclose(
                [rec["azimuth_deg"], rec["total_squared_nm2"], rec["max_10n_shaft_nm"]],
                [az, value, limit],
                atol=2e-7,
                rtol=0,
            )
    assert len(captured) == len(samples[::10])
    fine, best = min(feasible)
    chosen = plan["selected"]
    grid = min(
        (r["total_squared_nm2"], r["azimuth_deg"])
        for r in captured
        if r["max_10n_shaft_nm"] <= 14
    )
    assert grid == (chosen["total_squared_nm2"], chosen["azimuth_deg"])
    assert abs(best - grid[1]) <= plan["spacing_deg"] / 2 + 0.025
    np.testing.assert_allclose(
        live["arm_moves"][-1]["target"], chosen["pose_deg"], atol=0.006, rtol=0
    )
    return dict(
        checked_azimuths=len(samples),
        feasible=len(feasible),
        increment_deg=0.025,
        fine_best_deg=best,
        fine_total_squared_nm2=fine,
        selected=chosen,
        zero_azimuth=captured[0],
        final_operation=live["arm_moves"][-1]["operation_id"],
    )


def export_replay(folder, model, live, segments):
    import xml.etree.ElementTree as ET
    from joint_mount_chd_trial import candidate_scene
    from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT
    from joint_mount_chd_clamp_motion import DT

    xml, _ = candidate_scene(CandidateLayout.read(LAYOUT), live["station_angles_deg"])
    root = ET.fromstring(xml)
    root.find("option").set(
        "gravity", " ".join(repr(float(v)) for v in model.opt.gravity)
    )
    pose_file = folder / "installed-workcell.xml"
    ET.ElementTree(root).write(pose_file, encoding="utf-8", xml_declaration=True)
    native = mujoco.MjModel.from_xml_path(str(pose_file))
    assert compiled_digest(native) == compiled_digest(model)
    moves = live["arm_moves"][-2:]
    chunks = []
    for op in moves:
        parts = segments[op["operation_id"]]
        points = [parts[0][0]]
        for sub in parts:
            np.testing.assert_allclose(sub[0], points[-1], atol=2e-8, rtol=0)
            points.extend(sub[1:])
        chunks.append(np.array(points))
    np.testing.assert_allclose(chunks[0][-1], chunks[1][0], atol=2e-8, rtol=0)
    np.savez_compressed(
        folder / "park-trajectory.npz",
        dt_s=DT,
        withdraw_rad=chunks[0],
        park_rad=chunks[1],
        operation_ids=[m["operation_id"] for m in moves],
    )
