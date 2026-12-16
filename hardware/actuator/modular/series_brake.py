"""Quasi-static spring, clearance and slipping friction interface at one joint output."""

import math


class SeriesBrake:
    def __init__(
        self,
        *,
        axis,
        capacity_nm,
        delay_s,
        rise_s,
        stiffness_nm_rad,
        half_gap_rad,
        initial_flank=0,
        handover_s=0.0,
        controlled_seating=False,
        seating_rate_rad_s=10.0,
        commissioned_stiffness_nm_rad=None,
        transfer_witness=None,
    ):
        values = (
            capacity_nm,
            delay_s,
            rise_s,
            stiffness_nm_rad,
            half_gap_rad,
            initial_flank,
            handover_s,
            seating_rate_rad_s,
        )
        if (
            not all(math.isfinite(x) for x in values)
            or min(capacity_nm, rise_s, stiffness_nm_rad) <= 0
            or min(delay_s, half_gap_rad, handover_s) < 0
            or abs(initial_flank) > 1
            or type(axis) is not int
            or axis < 0
        ):
            raise ValueError("invalid independent brake parameters")
        self.axis = axis
        self.capacity = capacity_nm
        self.delay = delay_s
        self.rise = rise_s
        self.k = stiffness_nm_rad
        self.gap = half_gap_rad
        self.flank = initial_flank
        self.handover = handover_s
        if seating_rate_rad_s <= 0 or (controlled_seating and handover_s <= 0):
            raise ValueError("controlled seating needs a finite motion interval")
        self.commissioned_k = (
            self.k
            if commissioned_stiffness_nm_rad is None
            else commissioned_stiffness_nm_rad
        )
        if not math.isfinite(self.commissioned_k) or self.commissioned_k <= 0:
            raise ValueError("invalid commissioned torsional stiffness")
        self.witness = None
        if transfer_witness is not None:
            from transfer_witness import SimulatedTransferWitness

            if not controlled_seating:
                raise ValueError("instrumented transfer requires controlled seating")
            self.witness = SimulatedTransferWitness(**transfer_witness)
        self.rate = seating_rate_rad_s
        self.controlled_seating = controlled_seating
        self.seat_start = None
        self.last_residual = None
        self.anchor = None
        self.torque = self.work = self.peak = self.slip = 0.0

    def reaction(self, t, command, q):
        self.torque = 0.0
        if command is None or t + 1e-12 < command + self.delay:
            return 0.0
        if self.anchor is None:
            self.anchor = q - self.flank * self.gap
        relative = q - self.anchor
        strain = max(0, abs(relative) - self.gap)
        limit = self.capacity * min(1, max(0, (t - command - self.delay) / self.rise))
        self.torque = -math.copysign(min(self.k * strain, limit), relative)
        excess = max(0, strain - limit / self.k)
        self.anchor += math.copysign(excess, relative)
        self.work += excess * abs(self.torque)
        self.slip += excess
        self.peak = max(self.peak, abs(self.torque))
        return self.torque

    def predicted_reaction(self, position):
        """Elastic, fully seated reaction at a trial position, without advancing the clutch."""
        relative = position - self.anchor
        strain = max(0, abs(relative) - self.gap)
        return -math.copysign(
            min(self.commissioned_k * strain, self.capacity), relative
        )

    def transfer(self, t, command):
        if command is None or t + 1e-12 < command + self.delay + self.rise:
            return 0.0
        if self.handover == 0:
            return 1.0
        u = min(
            1, max(0, (t + 1e-12 - command - self.delay - self.rise) / self.handover)
        )
        return u * u * (3 - 2 * u)

    def seating_reference(self, t, command, q, load):
        """Quintic move from rest until shaft deflection can carry the holding load."""
        if (
            command is None
            or self.anchor is None
            or t + 1e-12 < command + self.delay + self.rise
        ):
            return None
        if self.seat_start is None:
            self.seat_start = q
        self.last_residual = load - self.torque
        target = self.anchor - math.copysign(
            self.gap + abs(load) / self.commissioned_k, load
        )
        u = min(1, max(0, (t - command - self.delay - self.rise) / self.handover))
        delta = target - self.seat_start
        blend = u**3 * (10 + u * (-15 + 6 * u))
        rate = 30 * u**2 * (1 - u) ** 2 / self.handover
        accel = 60 * u * (1 - u) * (1 - 2 * u) / self.handover**2
        return self.seat_start + delta * blend, delta * rate, delta * accel

    def report(self):
        return dict(
            **(
                {
                    "witness_samples": self.witness.records,
                    **(
                        {"witness_history": self.witness.audit_history}
                        if self.witness.audit_history
                        else {}
                    ),
                    "open_proof": [vars(s) for s in self.witness.gate.open_samples],
                }
                if self.witness is not None
                else {}
            ),
            last_seating_residual_nm=self.last_residual,
            peak_torque_nm=self.peak,
            final_torque_nm=self.torque,
            clutch_slip_rad=self.slip,
            friction_work_j=self.work,
            maximum_stored_elastic_j=self.peak**2 / (2 * self.k),
        )
