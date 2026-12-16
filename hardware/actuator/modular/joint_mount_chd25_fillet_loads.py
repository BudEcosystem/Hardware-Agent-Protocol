"""Gravity demand and base overturning contribution of the routed cables and clamps."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import numpy as np
import mujoco
from joint_mount_chd25_fillet_fit import OUT, LAYOUT, recorded, world_path, R
from workcell.microscope_acceptance.acceptance import sources

from kit import transform

DENSITY = 0.048  # kg/m, 25469 cable
G = 9.81


def first_moment(designs, qs, n):
    frames = np.array([LAYOUT.frames(q)[0][::2] for q in qs])
    clamp = next(
        (OUT.parents[2] / "chd-20").rglob("roboflex-25469/clamp-properties.json")
    )
    props = json.loads(clamp.read_bytes())
    mass = props["mass_kg"]
    ctr = (
        sum(p["mass_kg"] * np.array(p["center_m"]) for p in props["parts"].values())
        / mass
    )
    clocks = [
        designs[0][2],
        *[next(c[3] for c in designs if c[0] == i) for i in range(1, 6)],
    ]
    moment = np.zeros((len(qs), 3))
    for axis, clock in enumerate(clocks):
        for offset in (0, 2) if axis < 2 else (0,):
            local = transform(roll_z=90 * (clock + offset)) @ np.r_[1000 * ctr, 1.0]
            moment += mass * (frames[:, axis] @ local)[:, :3] / 1000
    for c in designs:
        world, _, _ = world_path(c, qs, frames, n)
        m = DENSITY * (c[4] + np.pi * R) / 1000
        ds = np.linalg.norm(np.diff(world, axis=1), axis=-1)
        moment += (
            m
            * np.sum((world[:, :-1] + world[:, 1:]) * ds[:, :, None], axis=1)
            / (2000 * ds.sum(1)[:, None])
        )
    return moment, 8 * mass


def main(file):
    designs = json.loads(file.read_bytes())["rows"]
    records, q = recorded()
    angles, idx = np.unique(q, axis=0, return_inverse=True)

    def gradient(step, n):
        deriv = []
        for axis in range(6):
            dq = np.zeros(6)
            dq[axis] = step
            # All microscope samples lie inside the configured travel limits.
            plus, _ = first_moment(designs, angles + dq, n)
            minus, _ = first_moment(designs, angles - dq, n)
            deriv.append(G * (plus[:, 2] - minus[:, 2]) / (2 * np.radians(step)))
        return np.stack(deriv, axis=1)

    coarse = gradient(0.05, 12)
    gravity = gradient(0.025, 24)
    residual = float(abs(gravity - coarse).max())
    assert residual < 0.015, residual
    moment, clamps = first_moment(designs, angles, 24)
    sources()
    from joint_mount_chd25_mcp import FittedPlant

    twin = FittedPlant(LAYOUT)
    bare = []
    loaded = []
    for pose, torque in zip(angles, gravity, strict=True):
        state = twin.state(pose)
        jac = np.empty((3, 6))
        mujoco.mj_jac(
            twin.model,
            state,
            jac,
            None,
            twin.load_point(state),
            twin.model.body("flange").id,
        )
        tool = 10 * np.linalg.norm(jac, axis=0)
        bare.append(abs(state.qfrc_bias) + tool)
        loaded.append(abs(state.qfrc_bias + torque) + tool)
    loaded = np.array(loaded)
    bare = np.array(bare)
    free = sum(c[4] + np.pi * R for c in designs) / 1000
    doc = dict(
        selection_sha256=sha256(file.read_bytes()).hexdigest(),
        recorded_stops=len(records),
        unique_poses=len(angles),
        free_cable_m=free,
        cable_mass_kg=DENSITY * free,
        clamp_mass_kg=clamps,
        added_vertical_base_force_n=G * (DENSITY * free + clamps),
        added_base_overturning_moment_max_nm=float(
            G * np.linalg.norm(moment[:, :2], axis=1).max()
        ),
        gravity_derivative_convergence_nm=residual,
        peak_added_gravity_by_axis_nm=abs(gravity).max(0).tolist(),
        bare_holding_with_10N_sphere_nm=bare.max(0).tolist(),
        fitted_holding_with_10N_sphere_nm=loaded.max(0).tolist(),
        maximum_total_nm=float(loaded.max()),
        provisional_63nm_envelope=bool(loaded.max() <= 63),
        method="Finite difference of gravitational potential for eight rigid clamps and the 15 moving shapes. The cable mass on each curve is normalized to its exact free length. Added loads omit connector tails, CAN, cable stiffness and friction. The base reaction assumes the specified rigid mounting.",
    )
    (OUT / "routed-gravity.json").write_text(json.dumps(doc, indent=2) + "\n")
    print(
        doc["maximum_total_nm"], doc["added_base_overturning_moment_max_nm"], residual
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("selection", type=Path)
    main(p.parse_args().selection)
