"""Compare three observed rest poses using the installed arm mass and power-loop springs."""

import json
from datetime import datetime
from itertools import product
import mujoco
import numpy as np

from joint_mount_chd_clamp_motion import DT
from joint_mount_chd_refusal_state import endpoint_summary
from joint_mount_chd_camera_loss import dial_values
from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT
from pickup_rack import radial


def rest_loads(model, data, q):
    data.qpos[:] = q
    data.qvel[:] = 0
    mujoco.mj_forward(model, data)
    gravity = data.qfrc_bias.copy()
    spring = data.qfrc_spring.copy()
    return gravity - spring


def energy_and_points(model, data, q):
    data.qpos[:] = q
    mujoco.mj_kinematics(model, data)
    tcp = data.site("tcp")
    points = tcp.xpos + np.array([[0.025], [0.05]]) * tcp.xmat.reshape(3, 3)[:, 2]
    energy = -model.body_mass @ (data.xipos @ model.opt.gravity)
    energy += 0.5 * model.jnt_stiffness @ (q - model.qpos_spring) ** 2
    return energy, points.copy()


def endpoint_load(model, data, position):
    q = np.deg2rad(position)
    nominal = rest_loads(model, data, q)
    gravity = data.qfrc_bias.copy()
    h = 1e-5
    cuts = [
        (
            energy_and_points(model, data, q + axis * h),
            energy_and_points(model, data, q - axis * h),
        )
        for axis in np.eye(model.nv)
    ]
    gradient = np.array([(a[0] - b[0]) / (2 * h) for a, b in cuts])
    np.testing.assert_allclose(gradient, nominal, atol=2e-7, rtol=0)
    jac_fd = np.array([(a[1] - b[1]) / (2 * h) for a, b in cuts])
    rest_loads(model, data, q)
    potential, points = energy_and_points(model, data, q)
    jac = np.empty((3, model.nv))
    torques = []
    for i, pt in enumerate(points):
        mujoco.mj_jac(model, data, jac, None, pt, model.body("flange").id)
        np.testing.assert_allclose(jac, jac_fd[:, i, :].T, atol=2e-8, rtol=0)
        torques.append(abs(nominal) + 10 * np.linalg.norm(jac, axis=0))
    return dict(
        joints_deg=position,
        rest_torque_nm=nominal.tolist(),
        gravity_nm=gravity.tolist(),
        opposing_loop_torque_nm=(nominal - gravity).tolist(),
        potential_j=potential,
        max_over_10n_force_nm=np.max(torques, axis=0).tolist(),
    )


def pose_resolution(model, measured, reported):
    """Forward-kinematic effect of encoder disagreement at the two socket depths."""
    data = mujoco.MjData(model)
    q = np.deg2rad(measured)
    _, original = energy_and_points(model, data, q)
    axis = data.site("tcp").xmat.reshape(3, 3)[:, 2].copy()

    def shifts(delta):
        _, pts = energy_and_points(model, data, q + delta)
        offset = 1000 * (pts - original)
        axial = offset @ axis
        transverse = np.linalg.norm(offset - axial[:, None] * axis, axis=1)
        return np.linalg.norm(offset, axis=1), transverse, axial

    actual, transverse, axial = shifts(np.deg2rad(np.subtract(reported, measured)))
    corners = [
        shifts(np.deg2rad(np.array(signs) * 360 / 65536))
        for signs in product((-1, 1), repeat=model.nv)
    ]
    return dict(
        contact_depths_mm=[25, 50],
        reported_displacement_mm=actual.tolist(),
        reported_lateral_mm=transverse.tolist(),
        reported_axial_mm=axial.tolist(),
        corner_cases=len(corners),
        maximum_one_count_corner_mm=np.max([v[0] for v in corners], axis=0).tolist(),
        maximum_one_count_corner_lateral_mm=np.max(
            [v[1] for v in corners], axis=0
        ).tolist(),
    )


def motion_summary(model, data, segments, initial):
    energy0 = energy_and_points(model, data, initial)[0]
    q = np.vstack([initial, *segments])
    torques = np.array([rest_loads(model, data, angles) for angles in q])
    dq = np.diff(q, axis=0)
    work = ((torques[1:] + torques[:-1]) * dq / 2).sum()
    energy1 = energy_and_points(model, data, q[-1])[0]
    np.testing.assert_allclose(work, energy1 - energy0, atol=2e-5, rtol=0)
    # Each segment includes its initial sample. Match the replay clock for the
    # moving shaft duty. Endpoints are observed separately at encoder resolution.
    integral = np.zeros(model.nv)
    for seg in segments:
        n = len(seg)
        values = torques[1 : 1 + n]
        integral += DT * np.sum((values[:-1] ** 2 + values[1:] ** 2) / 2, axis=0)
        torques = torques[n:]
    return dict(
        seconds=sum(len(s) - 1 for s in segments) * DT,
        rest_torque_squared_integral_nm2_s=integral.tolist(),
        shaft_work_j=work,
        potential_change_j=energy1 - energy0,
    )


def check_observations(rec, live):
    assert (
        rec["state"] == "parked"
        and rec["science_outcome"] == live["answer"]["outcome"] == "exposure_limited"
    )
    assert rec["submitted_frame"] == live["answer"]["frame_id"]
    assert rec["gain_bounds"] == live["answer"]["max_gain_projections"]
    moves = live["arm_moves"][-3:]
    assert [m["phase"] for m in moves] == ["turn light", "withdraw light", "park"]
    assert all(m["state"] == "completed" and m["lease"] for m in moves)
    assert (
        moves[0]["operation_id"] == rec["last_science_operation"]
        and moves[1:] == rec["operations"]
    )
    obs = rec["observations"]
    original, held, clear, parked, final = obs
    for a, b in zip(obs, obs[1:]):
        assert (
            endpoint_summary(a["joints"], b["joints"])["net_arm_endpoint"]
            != "insufficient_evidence"
        )
        assert (
            a["dials"]["epoch"] == b["dials"]["epoch"]
            and b["dials"]["sequence"] > a["dials"]["sequence"]
        )
        assert dial_values(a["dials"]) == dial_values(b["dials"]) == live["final_dials"]
    for a, b in [(original, held), (parked, final)]:
        assert (
            endpoint_summary(a["joints"], b["joints"])["net_arm_endpoint"]
            == "same_endpoint"
        )
    for o, m in zip([held, clear, parked], moves, strict=True):
        np.testing.assert_allclose(o["joints"]["value"], m["target"], atol=0.02, rtol=0)
    layout = CandidateLayout.read(LAYOUT)
    delta = (
        layout.frames(held["joints"]["value"])[1][:3, 3]
        - layout.frames(clear["joints"]["value"])[1][:3, 3]
    )
    axis = radial(live["station_angles_deg"]["light"])
    axial = delta @ axis
    cross = np.linalg.norm(delta - axial * axis)
    assert abs(axial - 25) < 0.1 and cross < 0.1
    assert (
        abs(held["joints"]["value"][-1] - clear["joints"]["value"][-1]) <= 360 / 65536
    )
    return dict(
        seat_observation_interval_ms=1000
        * (
            datetime.fromisoformat(held["joints"]["acquiredAt"])
            - datetime.fromisoformat(original["joints"]["acquiredAt"])
        ).total_seconds(),
        park_observation_interval_ms=1000
        * (
            datetime.fromisoformat(final["joints"]["acquiredAt"])
            - datetime.fromisoformat(parked["joints"]["acquiredAt"])
        ).total_seconds(),
        withdrawal_mm=axial,
        transverse_mm=cross,
        submitted_frame=rec["submitted_frame"],
    )


def compare(folder, live, model, segments):
    raw = folder / "indexed-offset-dim"
    rec = json.loads((raw / "exposure-park.json").read_bytes())
    report = check_observations(rec, live)
    data = mujoco.MjData(model)
    poses = [rec["observations"][i]["joints"]["value"] for i in (1, 2, 4)]
    loads = [endpoint_load(model, data, p) for p in poses]
    duty = json.loads((folder / "drive-duty.json").read_bytes())["operations"][-2:]
    transitions = []
    for i, move in enumerate(live["arm_moves"][-2:]):
        assert move["operation_id"] == duty[i]["operation"]
        submoves = segments[move["operation_id"]]
        np.testing.assert_allclose(
            np.rad2deg(submoves[-1][-1]), poses[i + 1], atol=0.02, rtol=0
        )
        s = motion_summary(model, data, submoves, submoves[0][0])
        assert abs(s["seconds"] - duty[i]["duration_s"]) < 1e-9
        transitions.append(dict(phase=move["phase"], **s))
    policies = {}
    cost = np.zeros(model.nv)
    t = 0.0
    for i, label in enumerate(["hold light", "withdraw and hold", "withdraw and park"]):
        if i:
            t += transitions[i - 1]["seconds"]
            cost += transitions[i - 1]["rest_torque_squared_integral_nm2_s"]
        rate = np.square(loads[i]["rest_torque_nm"])
        policies[label] = dict(
            endpoint=loads[i],
            travel_seconds=t,
            squared_torque_nm2_s={
                str(sec): (cost + (sec - t) * rate).tolist()
                for sec in (60, 600)
                if t <= sec
            },
        )
    report.update(
        policies=policies,
        transitions=transitions,
        scope="Quasi-static torque from modeled gravity and cable springs. Excludes guide and tool forces from duty, inertial and frictional torque, motor losses, and temperatures. Endpoint force envelopes separately apply 10 N at 25 and 50 mm.",
    )
    (folder / "park-loads.json").write_text(json.dumps(report, indent=2) + "\n")


def verify_drift(folder, live, model, segments):
    raw = folder / "indexed-offset-dim"
    rec = json.loads((raw / "exposure-park.json").read_bytes())
    injected = json.loads((raw / "injected-seat-readback.json").read_bytes())
    assert rec["state"] == "stopped" and not rec["operations"]
    assert rec["science_outcome"] == live["answer"]["outcome"] == "exposure_limited"
    assert rec["submitted_frame"] == live["answer"]["frame_id"]
    assert rec["gain_bounds"] == live["answer"]["max_gain_projections"]
    assert live["arm_moves"][-1]["operation_id"] == rec["last_science_operation"]
    assert live["fault"] == "exposure-limit closeout: " + rec["reason"]
    first, second = rec["observations"]
    assert (
        first["joints"] == injected["emitted"]
        and injected["counts"] == 3
        and injected["axis"] == 1
    )
    original = injected["actual"]
    assert {k: v for k, v in original.items() if k != "value"} == {
        k: v for k, v in first["joints"].items() if k != "value"
    }
    np.testing.assert_allclose(
        np.subtract(first["joints"]["value"], original["value"]),
        [3 * 360 / 65536, 0, 0, 0],
        atol=1e-12,
        rtol=0,
    )
    assert (
        endpoint_summary(original, second["joints"])["net_arm_endpoint"]
        == "same_endpoint"
    )
    seen = endpoint_summary(first["joints"], second["joints"])
    assert seen["net_arm_endpoint"] == "different_endpoint"
    assert (
        dial_values(first["dials"])
        == dial_values(second["dials"])
        == live["final_dials"]
    )
    (folder / "drift-check.json").write_text(
        json.dumps(
            dict(
                final_phase=live["arm_moves"][-1]["phase"],
                closeout_commands=0,
                fixture_truth_deg=original["value"],
                geometry=pose_resolution(
                    model, original["value"], first["joints"]["value"]
                ),
                controller_difference_deg=seen["maximum_joint_difference_deg"],
                optical_frame=rec["submitted_frame"],
                optical_outcome=rec["science_outcome"],
                stop_reason=rec["reason"],
                verified_joint_observations=2,
            ),
            indent=2,
        )
        + "\n"
    )
