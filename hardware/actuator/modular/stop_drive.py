"""Retained-drive stop controller for the simulation fixture, with a finite supply window."""

import numpy as np
import mujoco

from kit import CONTINUOUS_NM


class RetainedDrive:
    def __init__(
        self,
        twin,
        q,
        v,
        accel_deg_s2,
        power_available_s,
        control_period_s=None,
        interval_feedforward=False,
        reaction_preview=False,
    ):
        if (
            not np.isfinite([accel_deg_s2, power_available_s]).all()
            or min(accel_deg_s2, power_available_s) <= 0
        ):
            raise ValueError(
                "retained acceleration and available supply time must be positive"
            )
        if control_period_s is not None and (
            not np.isfinite(control_period_s) or control_period_s <= 0
        ):
            raise ValueError("control period must be finite and positive")
        if type(interval_feedforward) is not bool or (
            interval_feedforward and control_period_s is None
        ):
            raise ValueError("interval feedforward requires a sampled controller")
        if type(reaction_preview) is not bool or (
            reaction_preview and not interval_feedforward
        ):
            raise ValueError("reaction preview requires interval feedforward")
        self.reaction_preview = reaction_preview
        self.interval_feedforward = interval_feedforward
        self.control_period_s = control_period_s
        self.control_stride = 1
        self.output_saturated = False
        self.twin = twin
        self.q = q.copy()
        self.v = v.copy()
        groups = twin.camera_cable.twists(np.degrees(v)) if twin.camera_cable else []
        speed = max(abs(np.r_[np.degrees(v), groups]))
        # A 20% linear ramp at each end leaves 80% of the rectangular
        # acceleration area. This fixes duration for zero terminal speed.
        self.duration = max(
            control_period_s or twin.model.opt.timestep, speed / (0.8 * accel_deg_s2)
        )
        self.available_s = power_available_s
        self.command_time = None
        self.power_off = None
        self.release_reason = None
        self.last_powered_effort = None
        self.max_torque = np.zeros(len(q))
        self.saturation_s = 0.0
        self.positive_work = np.zeros(len(q))
        self.negative_work = np.zeros(len(q))
        self.squared_torque_integral = np.zeros(len(q))

    def reference(self, time):
        u = min(time / self.duration, 1.0)
        ramp = 0.2
        if u < ramp:
            a = u / ramp
            area = u * u / (2 * ramp)
            integral = u**3 / (6 * ramp)
        elif u <= 1 - ramp:
            a = 1.0
            area = u - ramp / 2
            integral = u * u / 2 - u * ramp / 2 + ramp * ramp / 6
        else:
            tail = 1 - u
            a = tail / ramp
            area = 1 - ramp - tail * tail / (2 * ramp)
            integral = (1 - ramp) / 2 - (1 - ramp) * tail + tail**3 / (6 * ramp)
        q = self.q + self.v * self.duration * (u - integral / (1 - ramp))
        v = self.v * (1 - area / (1 - ramp))
        acc = -self.v * a / ((1 - ramp) * self.duration)
        return q, v, acc

    def prepare(self, model, d, n, close, available, torque, backup=None):
        dt = model.opt.timestep
        if n == 0 and self.control_period_s is not None:
            self.control_stride = round(self.control_period_s / dt)
            if (
                self.control_stride < 1
                or abs(self.control_stride * dt - self.control_period_s) > 1e-10
            ):
                raise ValueError(
                    "control period must contain a whole number of physics steps"
                )
        sample = n % self.control_stride == 0
        t = n * dt
        if self.command_time is None and (
            t >= self.available_s
            or (sample and t >= self.duration and max(abs(np.degrees(d.qvel))) <= 0.1)
        ):
            self.command_time = t
            if backup is not None and backup.witness is not None:
                backup.witness.gate.close_challenge(t)
        engaged = (
            (t + 1e-12 >= self.command_time + close) & available
            if self.command_time is not None
            else np.zeros(model.nv, dtype=bool)
        )
        model.dof_frictionloss[:] = np.where(engaged, torque, 0.0)
        confirmed = engaged.copy()
        transfer = 0.0
        seat = None
        if backup is not None:
            axis = backup.axis
            load = d.qfrc_bias[axis] - d.qfrc_passive[axis] - d.qfrc_applied[axis]
            d.qfrc_applied[axis] += backup.reaction(t, self.command_time, d.qpos[axis])
            if backup.witness is not None and self.command_time is None:
                packet = backup.witness.acquire(
                    "open", t, load, backup.torque, d.qpos[axis]
                )
                if packet is not None:
                    backup.witness.gate.prove_open(t, packet)
            transfer = backup.transfer(t, self.command_time)
            # This is a modeled timer and transfer sequence. Production control
            # requires independent evidence of clamp and holding torque.
            confirmed[axis] = transfer >= 1.0
            if sample and backup.controlled_seating and self.power_off is None:
                seat = backup.seating_reference(
                    t, self.command_time, d.qpos[axis], load
                )
            if backup.controlled_seating and self.power_off is None and confirmed[axis]:
                if backup.witness is None:
                    confirmed[axis] = (
                        abs(load - backup.torque) <= 0.012
                        and abs(np.degrees(d.qvel[axis])) <= 0.05
                    )
                else:
                    # The sensor has its own clock. Service it between drive
                    # updates, but authorize motor release only at a drive edge
                    # with a fresh, accepted packet delivered at that edge.
                    if backup.witness.delivery_delay_s:
                        backup.witness.audit_history.append(
                            [
                                t,
                                float(load - backup.torque),
                                float(np.degrees(d.qvel[axis])),
                            ]
                        )
                    confirmed[axis] = backup.witness.measure(
                        t, load, backup.torque, d.qpos[axis], backup.commissioned_k
                    )
                    if (
                        backup.witness.records
                        and backup.witness.records[-1]["time_s"] == t
                    ):
                        backup.witness.records[-1]["truth"] = dict(
                            residual_nm=float(load - backup.torque),
                            speed_deg_s=float(np.degrees(d.qvel[axis])),
                        )
        confirmed_now = sample and np.all(confirmed)
        if self.power_off is None and (confirmed_now or t >= self.available_s):
            self.power_off = t
            self.release_reason = "supply-exhausted"
            if confirmed_now:
                self.release_reason = (
                    "modeled-transfer-complete" if backup else "brakes-confirmed"
                )
                if backup is not None and backup.witness is not None:
                    self.release_reason = "simulated-witness-confirmed"
        if self.power_off is not None:
            d.ctrl[:] = 0.0
            return
        if not sample:
            return
        q, v, acc = self.reference(t)
        if self.interval_feedforward:
            # A drive applies one torque for the entire communication interval.
            # Deliver the planned velocity change over that interval, including
            # the last fraction of a ramp that ends between control updates.
            period = self.control_period_s
            end_velocity = self.reference(t + period)[1]
            acc = (end_velocity - v) / period
        if seat is not None:
            if self.interval_feedforward:
                end_seat = backup.seating_reference(
                    t + period, self.command_time, d.qpos[axis], load
                )
                seat = (seat[0], seat[1], (end_seat[1] - seat[1]) / period)
            q[axis], v[axis], acc[axis] = seat
            if backup.witness is not None:
                q[axis] += backup.witness.offset_rad
        # Model-based simulation feedforward plus position and velocity correction.
        requested_acc = acc + 100 * (q - d.qpos) + 20 * (v - d.qvel)
        if seat is not None:
            requested_acc[axis] = (
                acc[axis]
                + backup.rate**2 * (q[axis] - d.qpos[axis])
                + 2 * backup.rate * (v[axis] - d.qvel[axis])
            )
        effort = np.empty(model.nv)
        mujoco.mj_mulM(model, d, effort, requested_acc)
        effort += d.qfrc_bias - d.qfrc_passive - d.qfrc_applied
        if self.reaction_preview and seat is not None:
            # Fixed motor effort must balance spring loading across the sample.
            # Estimate mean reaction on the planned local motion using two-point
            # quadrature. Evaluate the elastic model without advancing its state.
            mean_reaction = 0.0
            for fraction in (0.21132486540518713, 0.7886751345948129):
                h = fraction * period
                position = (
                    d.qpos[axis] + h * d.qvel[axis] + 0.5 * h * h * requested_acc[axis]
                )
                mean_reaction += 0.5 * backup.predicted_reaction(position)
            effort[axis] += backup.torque - mean_reaction
        if backup is not None and not backup.controlled_seating:
            effort[backup.axis] *= 1.0 - transfer
        self.output_saturated = max(abs(effort)) > CONTINUOUS_NM
        d.ctrl[:] = np.clip(effort, -CONTINUOUS_NM, CONTINUOUS_NM)
        self.max_torque = np.maximum(self.max_torque, abs(d.ctrl))

    def work(self, tau, v0, v1, dt):
        if self.power_off is None:
            self.last_powered_effort = tau.copy()
            if self.output_saturated:
                self.saturation_s += dt
        work = tau * (v0 + v1) * (0.5 * dt)
        self.squared_torque_integral += np.square(tau) * dt
        self.positive_work += np.maximum(0, work)
        self.negative_work += np.minimum(0, work)

    def report(self):
        return dict(
            **(
                {"control_period_s": self.control_period_s}
                if self.control_period_s is not None
                else {}
            ),
            **({"interval_feedforward": True} if self.interval_feedforward else {}),
            **({"reaction_preview": True} if self.reaction_preview else {}),
            ramp_duration_s=self.duration,
            available_supply_s=self.available_s,
            brake_command_s=self.command_time,
            motor_off_s=self.power_off,
            release_reason=self.release_reason,
            last_powered_actuator_nm=(
                self.last_powered_effort.tolist()
                if self.power_off is not None and self.last_powered_effort is not None
                else None
            ),
            peak_drive_torque_nm=self.max_torque.tolist(),
            torque_saturation_s=self.saturation_s,
            squared_torque_integral_nm2s=self.squared_torque_integral.tolist(),
            positive_shaft_work_j=self.positive_work.tolist(),
            negative_shaft_work_j=self.negative_work.tolist(),
        )
