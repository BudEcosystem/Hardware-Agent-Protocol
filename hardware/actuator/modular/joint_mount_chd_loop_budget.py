"""Inverse static load budget for joint-spanning power leads during an actual route."""

import numpy as np
from joint_mount_chd_harness_loads import (
    CASES,
    FIELD,
    coefficients,
    plant_for,
    routes,
)
from joint_mount_chd_mount_cone import native_check

LIMIT_NM = 14.0


class LoopBudget:
    def __init__(self, layout, *, design_rate=1.2):
        branches = routes(layout.to_spec())
        plant = plant_for(layout, branches, *CASES["extra"])
        self.spanning = np.array(
            [sum(b.module_index > at.module_index for b in branches) for at in branches]
        )
        self.coeff = []
        for depth in (25, 50):
            coeff = coefficients(plant, depth)
            native_check(plant, coeff, depth)
            self.coeff.append(coeff.reshape(27, 4, 6))
        self.reserve = np.full(4, np.inf)
        self.k_limit = np.full(4, np.inf)
        self.witnesses = {}
        self.samples = 0
        self.design_rate = design_rate
        self.root_intercepts = np.full(2, -np.inf)
        self.other_peak_nm = 0.0

    def observe(self, move, angles_deg):
        # Angles may come from a training motor trace or the load-side replay.
        for start in range(0, len(angles_deg), 8192):
            q = np.radians(angles_deg[start : start + 8192])
            b = np.stack([np.ones_like(q), np.cos(q), np.sin(q)], axis=-1)
            weights = np.einsum("pi,pj,pk->pijk", b[:, 1], b[:, 2], b[:, 3]).reshape(
                -1, 27
            )
            x, y, z = -FIELD / 9.81
            c, s = b[:, 0, 1:].T
            field = np.column_stack([x * c + y * s, y * c - x * s, np.full_like(c, z)])
            planes = [
                (weights @ co.reshape(27, 24)).reshape(-1, 4, 6) for co in self.coeff
            ]
            bias = np.einsum("pji,pi->pj", planes[0][:, :, :3], field)
            lever = np.array([np.linalg.norm(v[:, :, 3:], axis=2) for v in planes])
            force = 10 * lever.max(axis=0)
            held = bias + q * self.spanning * self.design_rate
            intercepts = [
                np.max(force[:, 0] + held[:, 0]),
                np.max(force[:, 0] - held[:, 0]),
            ]
            self.root_intercepts = np.maximum(self.root_intercepts, intercepts)
            self.other_peak_nm = max(
                self.other_peak_nm, float(np.max(force[:, 1:] + abs(held[:, 1:])))
            )
            self.reserve = np.minimum(
                self.reserve, (LIMIT_NM - force - abs(bias)).min(axis=0)
            )
            # |bias + n*k*q| + force <= limit with a common restoring k >= 0,
            # each loop stress-free at zero. A bend or co-rotating clamp can differ.
            slope = q * self.spanning
            bound = np.full_like(q, np.inf)
            np.divide(
                LIMIT_NM - force - np.sign(slope) * bias,
                abs(slope),
                out=bound,
                where=abs(slope) > 1e-12,
            )
            for j, i in enumerate(bound.argmin(axis=0)):
                if bound[i, j] < self.k_limit[j]:
                    self.k_limit[j] = bound[i, j]
                    self.witnesses[f"J{j + 1}"] = dict(
                        phase=move["phase"],
                        operation=move.get("operation_id"),
                        pose_deg=np.degrees(q[i]).tolist(),
                        contact_mm=(25, 50)[lever[:, i, j].argmax()],
                        rigid_gravity_nm=float(bias[i, j]),
                        force_envelope_nm=float(force[i, j]),
                        branch_count=int(self.spanning[j]),
                        k_nm_rad=float(bound[i, j]),
                    )
            self.samples += len(q)

    def screened_demand(self, neutral_deg):
        shift = self.spanning[0] * self.design_rate * np.radians(neutral_deg)
        return float(
            max(
                self.other_peak_nm,
                self.root_intercepts[0] - shift,
                self.root_intercepts[1] + shift,
            )
        )

    def report(self):
        if not self.samples or np.any(self.reserve < 0):
            raise ValueError(
                "expected a nonempty route within its static holding limit"
            )
        return dict(
            samples=self.samples,
            branches_crossing=self.spanning.tolist(),
            min_additional_unknown_sign_torque_nm=self.reserve.tolist(),
            maximum_zero_neutral_branch_stiffness_nm_rad=[
                float(x) if np.isfinite(x) else None for x in self.k_limit
            ],
            witnesses=self.witnesses,
        )
