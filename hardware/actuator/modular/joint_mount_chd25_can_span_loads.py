"""Static gravity contribution of five CAN spans and six grips on attained joint stops."""

from hashlib import sha256
import json
import numpy as np
import mujoco
from joint_mount_chd25_can_spans import WORK, DATA, LAYOUT, path
from joint_mount_chd25_fillet_loads import first_moment, G
from workcell.microscope_acceptance.acceptance import sources
from kit import transform


def can_first_moment(qs, n, rows, mounts, stock):
    f = np.array([LAYOUT.frames(a)[0][::2] for a in qs])
    moment = np.zeros((len(qs), 3))
    for j, m in enumerate(mounts["placements"]):
        point = (
            transform(z=m["shift_z_mm"], roll_z=m["clock_deg"])
            @ np.r_[stock["center_mm"], 1.0]
        )
        moment += stock["mass_kg"] * (f[:, j] @ point)[:, :3] / 1000.0
    for j, r in enumerate(rows):
        local = path(j, mounts, qs[:, j], r, n)[0]
        world = local @ f[:, j, :3, :3].transpose(0, 2, 1) + f[:, j, None, :3, 3]
        ds = np.linalg.norm(np.diff(world, axis=1), axis=2)
        moment += (
            (0.103 * r[0] / 1000)
            * np.sum((world[:, 1:] + world[:, :-1]) * ds[:, :, None], axis=1)
            / (2000 * ds.sum(1)[:, None])
        )
    return moment


def run():
    schedule = WORK / "full-span-design.json"
    rows = json.loads(schedule.read_bytes())["rows"]
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    stock = json.loads((WORK / "grip-mass.json").read_bytes())
    dc = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    cases = json.loads((DATA / "five-mission-review.json").read_bytes())["cases"]
    settled = [
        m["settled_deg"]
        for name in cases
        for m in json.loads((DATA / name / "mission.json").read_bytes())["moves"]
    ]
    q = np.unique(settled, axis=0)

    def gradient(step, n):
        both = []
        can = []
        for axis in range(6):
            dq = np.eye(6)[axis] * step
            cp, cm = can_first_moment(q + dq, n, rows, mounts, stock), can_first_moment(
                q - dq, n, rows, mounts, stock
            )
            dp, dm = first_moment(dc, q + dq, n)[0], first_moment(dc, q - dq, n)[0]
            scale = G / (2 * np.radians(step))
            can.append(scale * (cp[:, 2] - cm[:, 2]))
            both.append(can[-1] + scale * (dp[:, 2] - dm[:, 2]))
        return np.array(both).T, np.array(can).T

    coarse, _ = gradient(0.05, 12)
    torques, ct = gradient(0.025, 24)
    error = float(abs(coarse - torques).max())
    assert error < 0.015
    sources()
    from joint_mount_chd25_mcp import FittedPlant

    arm = FittedPlant(LAYOUT)
    capacity = []
    bare = []
    compliance = []
    for pose, t, cable_torque in zip(q, torques, ct, strict=True):
        state = arm.state(pose)
        jac = np.empty((3, 6))
        mujoco.mj_jac(
            arm.model,
            state,
            jac,
            None,
            arm.load_point(state),
            arm.model.body("flange").id,
        )
        lever = np.linalg.norm(jac, axis=0)
        # Max incremental linear deflection for all joints of stiffness at least K
        # is bounded to first order by this coefficient divided by K in Nm/rad.
        compliance.append(1000 * float(lever @ abs(cable_torque)))
        tool = 10 * lever
        capacity.append(abs(state.qfrc_bias + t) + tool)
        bare.append(abs(state.qfrc_bias) + tool)
    canmoment = can_first_moment(q, 24, rows, mounts, stock)
    combined = canmoment + first_moment(dc, q, 24)[0]
    free = sum(r[0] for r in rows) / 1000
    mass = free * 0.103 + 6 * stock["mass_kg"]
    report = dict(
        schedule_sha256=sha256(schedule.read_bytes()).hexdigest(),
        recorded_stops=len(settled),
        unique_poses=len(q),
        can_free_length_m=free,
        can_free_mass_kg=free * 0.103,
        six_grips_kg=6 * stock["mass_kg"],
        can_weight_n=mass * G,
        can_base_moment_nm=float(G * np.linalg.norm(canmoment[:, :2], axis=1).max()),
        dc_plus_can_base_moment_nm=float(
            G * np.linalg.norm(combined[:, :2], axis=1).max()
        ),
        can_peak_gravity_by_axis_nm=abs(ct).max(0).tolist(),
        combined_holding_with_10N_sphere_nm=np.max(capacity, axis=0).tolist(),
        bare_holding_with_10N_sphere_nm=np.max(bare, axis=0).tolist(),
        can_only_tip_compliance=dict(
            coefficient_mm_Nm_per_rad=max(compliance),
            limiting_pose_deg=q[int(np.argmax(compliance))].tolist(),
            example_motor_stiffness_Nm_per_arcmin=10.0,
            example_tip_shift_bound_mm=max(compliance) * np.radians(1 / 60) / 10,
            required_uniform_stiffness_Nm_per_arcmin_for_0p10_mm=max(compliance)
            * np.radians(1 / 60)
            / 0.1,
            scope="First-order Jacobian bound at the tool load point for the change in gravity after adding CAN. The stiffness example and 0.10 mm allocation are illustrative. Measure the effective loaded drivetrain and mount stiffness, backlash and closed-loop behavior.",
        ),
        gradient_convergence_nm=error,
        method="Gravity potential on prescribed cable centerlines at recorded stops. Rigid installation and 10 N tool force in any direction. Cabinet and drive tails, cable elasticity, retention forces and transient acceleration excluded.",
    )
    (WORK / "combined-static-loads.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(mass, float(np.max(capacity)), error)


if __name__ == "__main__":
    run()
