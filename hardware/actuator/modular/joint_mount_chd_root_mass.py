"""Reconcile six exposed power spans and occupied grips with the installed DC mass budget."""

from collections import defaultdict
import csv
import json
import numpy as np

from joint_mount_chd_distal_cable import CUT_MM, SELECTED
from joint_mount_chd_harness_loads import FIELD, spans
from joint_mount_chd_middle_cable import (
    LEADS as MIDDLE,
    geometry as middle_geometry,
    sections,
)
from joint_mount_chd_root_cable import BASE, CLAMP, DEST, JACKET_MM, LEADS, geometry
from joint_mount_chd_swept_cable import chain, envelopes
from joint_mount_chd_terminal_bus import routes
from kit import Layout, transform

DENSITY = 0.060  # kg/m used by the installed branch model
GRIP_MM = 18.0


def first_moment(axis, angles, leads, solve, clock):
    """Mass-weighted first moment in kg m, in the source stator frame."""
    total = np.zeros((len(angles), 3))
    difference = 0.0
    for lead in leads:
        lane = lead.lane if solve else 4
        grip = (transform(roll_z=clock) @ [(10 * lane - 25), 64, 66, 1])[:3]
        cut = lead.length if solve else CUT_MM
        for start in range(0, len(angles), 1024):
            sl = slice(start, start + 1024)
            local = angles[sl]
            g = solve(local, lead) if solve else None
            moments = []
            for count in (16, 32):
                if g is None:
                    p, r = envelopes(local, count)
                    p = p.reshape(len(local), 4, count, 3)
                    lengths = (r - JACKET_MM / 2) * (2 * count)
                else:
                    p = sections(lead, g, (np.arange(count) + 0.5) / count)
                    lengths = g["lengths"]
                moments.append((p.mean(axis=2) * lengths[:, :, None]).sum(axis=1))
            # Richardson extrapolation of the composite midpoint rule on each smooth arc.
            corrected = moments[1] + (moments[1] - moments[0]) / 3
            difference = max(
                difference,
                float(np.linalg.norm((corrected - moments[1]) / cut, axis=1).max()),
            )
            total[sl] += (corrected + GRIP_MM * grip) * DENSITY * 1e-6
    return total, dict(
        source_joint=axis,
        kg=len(leads) * (cut + GRIP_MM) * DENSITY / 1000,
        max_change_from_32_midpoints_mm=difference,
    )


def run():
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    layout = Layout.read(BASE / "layout.json")
    branches = routes(layout.to_spec())
    old = defaultdict(lambda: np.zeros(4))
    # Subtract the common upstream allowance from both old and new models.
    for branch in branches:
        for sign, b in [(1, branch), (-1, branches[0])]:
            for name, length, center in spans(layout, b, 0.055):
                index = int("".join(ch for ch in name if ch.isdigit()))
                old[index] += sign * DENSITY * length * np.r_[center, 1.0]
    source_rows = []
    moments = []
    for j, (leads, solve, clock) in enumerate(
        [(LEADS, geometry, 90), (MIDDLE, middle_geometry, 270), ([SELECTED], None, 0)]
    ):
        angles, ix = np.unique(q[:, j], return_inverse=True)
        m, row = first_moment(j + 1, angles, leads, solve, clock)
        moments.append(m[ix])
        source_rows.append(row)
    mass = sum(r["kg"] for r in source_rows)
    np.testing.assert_allclose(mass, sum(v[3] for v in old.values()), atol=1e-12)
    increments = []
    for i in range(0, len(q), 2048):
        sl = slice(i, i + 2048)
        f = chain(layout, q[sl])
        reference = np.zeros((len(q[sl]), 3))
        revised = reference.copy()
        for index, prop in old.items():
            h = f[f"{index}-fixed"]
            reference += h[:, :3, :3] @ prop[:3] + h[:, :3, 3] * prop[3] / 1000
        for j, index in enumerate((0, 4, 8)):
            h = f[f"{index}-fixed"]
            revised += (h[:, :3, :3] @ moments[j][sl, :, None])[:, :, 0] + h[
                :, :3, 3
            ] * source_rows[j]["kg"] / 1000
        increments.append(revised - reference)
    delta = np.concatenate(increments)
    torque = np.cross(delta, FIELD)
    norm = np.linalg.norm(torque, axis=1)
    top = int(norm.argmax())
    total_mass = sum((b.one_way_m - 0.5) * DENSITY for b in branches)
    rows = []
    for b in branches:
        axis = int(b.joint[1:])
        lengths = [
            next((lead.length for lead in LEADS if lead.lane == axis), 0.0),
            next((lead.length for lead in MIDDLE if lead.lane == axis), 0.0),
            CUT_MM if axis == 4 else 0.0,
        ]
        grip = (axis - 1) * GRIP_MM
        remainder = b.one_way_m * 1000 - sum(lengths) - grip
        np.testing.assert_allclose(remainder, 732.0, atol=1e-8)
        rows.append(
            [
                b.joint,
                1,
                b.one_way_m * 1000,
                *lengths,
                grip,
                remainder,
                (b.one_way_m - 0.5) * DENSITY * 1000,
            ]
        )
    with (DEST / "power-branch-bom.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "destination",
                "continuous_two_conductor_branches",
                "one_way_allocation_mm",
                "J1_J2_free_mm",
                "J2_J3_free_mm",
                "J3_J4_free_mm",
                "source_grips_total_mm",
                "remaining_cabinet_and_local_allocation_mm",
                "modeled_arm_supported_mass_g",
            ]
        )
        writer.writerows(rows)
    report = dict(
        states=len(q),
        density_kg_m=DENSITY,
        gravity_arm_m_s2=FIELD.tolist(),
        groups=source_rows,
        relocated_mass_kg=mass,
        original_supported_mass_kg=total_mass,
        remaining_supported_mass_kg=total_mass - mass,
        maximum_gravity_moment_change_Nm=norm[top],
        component_ranges_Nm=[torque.min(0).tolist(), torque.max(0).tolist()],
        witness=dict(
            tick=top,
            q_deg=np.rad2deg(q[top]).tolist(),
            root_moment_change_Nm=torque[top].tolist(),
            relocated_mass_centroid_shift_mm=(delta[top] / mass * 1000).tolist(),
        ),
    )
    (DEST / "gravity-redistribution.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
