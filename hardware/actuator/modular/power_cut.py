"""Power-loss integration for the arm twin. Forces are quasi-static between cable solves."""

import copy

import mujoco
import numpy as np

from kit import CLOSE_S, HOLDING_NM, LIMIT_DEG


def axis_values(value, axes, name):
    v = np.asarray(value, dtype=float)
    if v.ndim == 0:
        v = np.full(axes, v)
    if v.shape != (axes,) or not np.isfinite(v).all():
        raise ValueError(
            f"{name} requires a finite scalar or one finite value per axis"
        )
    return v


def simulate(
    twin,
    initial,
    velocity_deg_s=0.0,
    *,
    brake_available=True,
    close_s=CLOSE_S,
    brake_torque_nm=HOLDING_NM,
    brake_rise_s=0.0,
    horizon_s=0.8,
    trace=False,
    retained_drive=None,
    independent_brake=None,
    step_s=None,
    contact_load=None,
    observe_step=None,
):
    model = copy.copy(twin.model)
    if step_s is not None:
        if not np.isfinite(step_s) or step_s <= 0:
            raise ValueError("stop timestep must be finite and positive")
        model.opt.timestep = step_s
    dt = model.opt.timestep
    axes = model.nv
    velocity = axis_values(velocity_deg_s, axes, "initial velocity")
    close = axis_values(close_s, axes, "brake closing delay")
    available = np.asarray(brake_available)
    if available.dtype != np.dtype(bool) or available.shape not in ((), (axes,)):
        raise ValueError(
            "brake availability requires a boolean or one boolean per axis"
        )
    torque = axis_values(brake_torque_nm, axes, "brake torque")
    if (
        min(close) < 0
        or min(torque) < 0
        or not np.isfinite(horizon_s)
        or horizon_s <= 0
    ):
        raise ValueError("provide nonnegative brake parameters and a positive horizon")
    if abs(round(horizon_s / dt) * dt - horizon_s) > 1e-10:
        raise ValueError("stop horizon must be a whole number of simulation steps")
    rise = axis_values(brake_rise_s, axes, "brake torque rise time")
    if min(rise) < 0 or (np.any(rise) and retained_drive is not None):
        raise ValueError("brake rise requires nonnegative times on a motor-off stop")
    ramped = np.any(rise > 0)
    peak_motor = np.zeros(axes)
    d = twin.state(initial)
    d.qvel[:] = np.radians(velocity)
    d.ctrl[:] = 0
    mujoco.mj_forward(model, d)
    start = d.qpos.copy()
    controller = None
    if retained_drive is not None:
        from stop_drive import RetainedDrive

        controller = RetainedDrive(twin, start, d.qvel, **retained_drive)
    backup = None
    if independent_brake is not None:
        from series_brake import SeriesBrake

        backup = SeriesBrake(**independent_brake)
        if backup.axis >= axes or np.broadcast_to(available, (axes,))[backup.axis]:
            raise ValueError(
                "select an unavailable primary axis for independent brake trials"
            )
    route = None
    if twin.layout.harness:
        from motor_harness import RouteMonitor

        route = RouteMonitor(twin.layout, twin.tool_force_n)

    def sites():
        points = {
            "flange": d.site("tcp").xpos.copy(),
            "load_point": twin.load_point(d).copy(),
        }
        if twin.layout.head:
            points["sensor"] = d.site("sensor").xpos.copy()
        return points

    origins = sites()
    previous = origins
    excursion = dict.fromkeys(origins, 0.0)
    travel = dict.fromkeys(origins, 0.0)
    peak_angle = np.zeros(axes)
    peak_effort = np.zeros(axes)
    brake_work = np.zeros(axes)
    peak_cable_torque = np.zeros(axes)
    clearance = twin.clearance(d)
    cable = twin.camera_cable
    twist = np.abs(cable.twists(np.degrees(start))) if cable else None
    peak_accel = 0.0
    peak_speed = max(np.abs(cable.twists(velocity))) if cable else 0.0
    last_motion = 0.0 if np.max(abs(velocity)) > 0.1 else None
    failure = None
    samples = []
    if trace:
        samples.append(
            dict(
                time_s=0.0, q_deg=np.degrees(start).tolist(), v_deg_s=velocity.tolist()
            )
        )
    friction_kind = int(mujoco.mjtConstraint.mjCNSTR_FRICTION_DOF)
    first_violation = {}

    def suspended(force=False):
        reaction, report = route.observe(np.degrees(d.qpos), force=force)
        for name, ok in report["checks"].items():
            if not ok:
                first_violation.setdefault(name, d.time)
        for key in (
            "carrier_clearance_mm",
            "drop_to_solid_mm",
            "drop_to_drop_mm",
            "lead_to_frame_mm",
            "arm_to_frame_mm",
        ):
            limit = report["extrema"].get(key)
            if limit and limit["value"] <= 0:
                raise ValueError(f"noncontact model reached {key} at {limit['where']}")
        if not all(
            report["checks"][key]
            for key in ("span_solution", "exits_outward", "straight_clamp_departure")
        ):
            raise ValueError("span left its supported clamp boundary")
        return reaction

    if contact_load is not None:
        contact_load.begin_stop(d)
    total = round(horizon_s / dt)
    for n in range(total):
        if controller is None:
            model.dof_frictionloss[:] = np.where(
                (n * dt >= close - 1e-12) & available, torque, 0.0
            )
            if ramped:
                # Midstep capacity of a linear build-up following mechanical contact.
                age = (n + 0.5) * dt - close
                fraction = np.clip(age / np.where(rise > 0, rise, 1.0), 0.0, 1.0)
                model.dof_frictionloss[:] = np.where(
                    rise > 0, torque * available * fraction, model.dof_frictionloss
                )
        d.qfrc_applied[:] = twin.applied_tool_torque(d) if twin.loaded else 0.0
        if route:
            try:
                reaction = suspended()
            except ValueError as exc:
                failure = dict(time_s=d.time, message=str(exc))
                break
            d.qfrc_applied[:] += reaction
            peak_cable_torque = np.maximum(peak_cable_torque, abs(reaction))
        if contact_load is not None:
            d.qfrc_applied[-1] += contact_load.reaction_nm
        if controller is not None:
            controller.prepare(model, d, n, close, available, torque, backup)
        elif backup is not None:
            d.qfrc_applied[backup.axis] += backup.reaction(
                n * dt, 0.0, d.qpos[backup.axis]
            )
        position_before = d.qpos.copy() if observe_step is not None else None
        velocity_before = d.qvel.copy()
        mujoco.mj_step(model, d)
        if observe_step is not None:
            observe_step(position_before, velocity_before, d.qacc.copy(), d.ctrl.copy())
        peak_motor = np.maximum(peak_motor, abs(d.qfrc_actuator))
        if contact_load is not None:
            contact_issue = contact_load.after_step(d, dt)
            if contact_issue:
                failure = dict(time_s=d.time, message=contact_issue)
        if cable:
            peak_accel = max(peak_accel, max(np.abs(cable.twists(np.degrees(d.qacc)))))
        if controller is not None:
            controller.work(d.qfrc_actuator, velocity_before, d.qvel, dt)
        brake = np.zeros(axes)
        select = d.efc_type[: d.nefc] == friction_kind
        brake[d.efc_id[: d.nefc][select]] = d.efc_force[: d.nefc][select]
        peak_effort = np.maximum(peak_effort, abs(brake))
        # Work of the solver impulse at mean step velocity. Using the final
        # velocity alone loses kinetic energy on the last sliding step.
        brake_work -= brake * (velocity_before + d.qvel) * (0.5 * dt)
        mujoco.mj_forward(model, d)
        clearance = min(clearance, twin.clearance(d))
        peak_angle = np.maximum(peak_angle, abs(d.qpos - start))
        current = sites()
        for name, p in current.items():
            excursion[name] = max(
                excursion[name], 1000 * np.linalg.norm(p - origins[name])
            )
            travel[name] += 1000 * np.linalg.norm(p - previous[name])
        previous = current
        if np.max(abs(np.degrees(d.qvel))) > 0.1:
            last_motion = d.time
        if cable:
            peak_speed = max(peak_speed, max(np.abs(cable.twists(np.degrees(d.qvel)))))
            twist = np.maximum(twist, np.abs(cable.twists(np.degrees(d.qpos))))
            peak_accel = max(peak_accel, max(np.abs(cable.twists(np.degrees(d.qacc)))))
        if trace and ((n + 1) % 5 == 0 or n + 1 == total or failure is not None):
            samples.append(
                dict(
                    time_s=d.time,
                    q_deg=np.degrees(d.qpos).tolist(),
                    v_deg_s=np.degrees(d.qvel).tolist(),
                    brake_effort_nm=brake.tolist(),
                    displacement_mm={
                        k: (1000 * (p - origins[k])).tolist()
                        for k, p in current.items()
                    },
                )
            )
        if failure is not None:
            break
        # Once a registered route leaves its rigid travel domain the noncontact model
        # can no longer predict a physical stop. Keep the last sample and explain the boundary.
        if clearance < 0.003:
            first_violation.setdefault("arm_clearance", d.time)
        if route and (max(abs(np.degrees(d.qpos))) > LIMIT_DEG or clearance <= 0):
            failure = dict(
                time_s=d.time,
                message="left registered joint travel or rigid clearance envelope",
            )
            break
    if route and failure is None:
        try:
            suspended(force=True)
        except ValueError as exc:
            failure = dict(time_s=d.time, message=str(exc))
    result = dict(
        max_drift_deg=np.degrees(peak_angle).max(),
        peak_motor_torque_nm=peak_motor.tolist(),
        final_speed_deg_s=max(abs(np.degrees(d.qvel))),
        min_clearance_mm=1000 * clearance,
        max_drift_per_axis_deg=np.degrees(peak_angle).tolist(),
        final_position_deg=np.degrees(d.qpos).tolist(),
        final_velocity_deg_s=np.degrees(d.qvel).tolist(),
        simulated_s=d.time,
        completed_horizon=failure is None,
        domain_failure=failure,
        first_route_violations_s=first_violation,
        peak_excursion_mm=excursion,
        travel_mm=travel,
        peak_brake_torque_nm=peak_effort.tolist(),
        brake_work_j=brake_work.tolist(),
        peak_cable_reaction_nm=peak_cable_torque.tolist(),
        settled_from_s=(0.0 if last_motion is None else min(d.time, last_motion + dt))
        if failure is None and d.time - (last_motion or 0.0) >= 0.100 - 1e-10
        else None,
    )
    if contact_load is not None:
        result["contact"] = contact_load.stop_report()
        contact_load.record_brakes(model, d, failure)
    if cable:
        result.update(
            peak_cable_twist_deg=max(twist),
            peak_cable_speed_deg_s=peak_speed,
            within_normal_cable_speed=bool(peak_speed <= cable.speed_deg_s),
            peak_cable_accel_deg_s2=peak_accel,
            within_cable_twist=bool(np.all(twist <= cable.budgets)),
            within_normal_cable_acceleration=bool(peak_accel <= cable.accel_deg_s2),
        )
    if route:
        result["harness"] = route.audit.result() if route.audit.extrema else None
    if controller is not None:
        result["retained_drive"] = controller.report()
    if backup is not None:
        result["independent_brake"] = backup.report()
    if trace:
        result["trace"] = samples
    return result
