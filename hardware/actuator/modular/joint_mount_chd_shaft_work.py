"""Reconstruct generalized shaft work at every servo tick of an archived HMS work order."""

import argparse
from pathlib import Path
import json

import mujoco
import numpy as np

from joint_mount_chd_workcell_mount_trial import CASE, acceptance, InclinedMount
from joint_mount_chd_mount_cone import LAYOUT, CandidateLayout
from joint_mount_chd_reference_audit import transport
from joint_mount_chd_site_enrollment import REPLAY_MODEL_DIGEST
from joint_mount_chd_trial import candidate_scene
from twin import DT, Twin

ROOT = LAYOUT.parents[2]
MICROSCOPE = ROOT / "arrangement-screen/mount-cone/microscope"
SOURCES = {
    "inspection": MICROSCOPE / "camera-loss/freshness-gated",
    "recovery": MICROSCOPE / "recovery/park",
}


def read(path):
    return json.loads(path.read_bytes())


def rebuild(name, out):
    source = SOURCES[name]
    folder = source / CASE
    live, mech, duty = (
        read(f)
        for f in (
            folder / "result.json",
            folder / "mechanics.json",
            source / "drive-duty.json",
        )
    )
    assert live["assembly"] == mech["assembly"] == CandidateLayout.read(LAYOUT).identity
    assert duty["mechanics_sha256"] == acceptance.digest(folder / "mechanics.json")
    assert duty["reference_sha256"] == acceptance.digest(
        folder / "reference-transport.json"
    )
    layout = CandidateLayout.read(LAYOUT)
    xml, groups = candidate_scene(layout, live["station_angles_deg"])

    class Recorder(Twin):
        def build_scene(self, layout):
            return xml, groups

        def screen(self, d, static):
            face = d.site("tcp")
            normal = face.xmat.reshape(3, 3)[:, 2]
            points = face.xpos + np.array([[0.025], [0.050]]) * normal
            if d.time == 0:
                self.start = d.qpos.copy()
                self.initial_potential = -self.model.body_mass @ (
                    d.xipos @ self.model.opt.gravity
                )
            else:
                self.positions.append(d.qpos.copy())
                self.velocities.append(d.qvel.copy())
                self.torques.append(d.qfrc_actuator.copy())
                self.tool_chords.append(
                    np.linalg.norm(points - self.previous_points, axis=1)
                )
            self.previous_points = points

    sim = Recorder(layout)
    sim.model.opt.gravity[:] = InclinedMount(2, 170).gravity
    sim.reference_transport, reference = transport(folder)
    sim.positions, sim.velocities, sim.torques = [], [], []
    sim.tool_chords = []
    phases, work, balances = [], [], []
    for action, h in zip(live["arm_moves"], mech["reversal"]["history"], strict=True):
        assert action["lease"] and h["accepted"] and action["state"] == "completed"
        assert action["operation_id"] == h["operation_id"]
        first = len(sim.positions)
        for segment in h["segments"]:
            start = len(sim.positions)
            end = sim.move(
                segment["initial_upstream_deg"],
                segment["target_upstream_deg"],
                sensor_tracking=True,
            )
            stop = len(sim.positions)
            assert stop - start == segment["samples"] - 1
            q = np.vstack([sim.start, *sim.positions[start:stop]])
            dq = np.diff(q, axis=0)
            torque = np.array(sim.torques[start:stop])
            v = np.array(sim.velocities[start:stop])
            # Signed work of the held torque over the actual integrated displacement.
            w = torque * dq
            work.append(w)
            np.testing.assert_allclose(dq, v * DT, atol=1e-14, rtol=0)
            potential = -sim.model.body_mass @ (end.xipos @ sim.model.opt.gravity)
            mujoco.mj_energyVel(sim.model, end)
            viscous = (np.square(v) * sim.model.dof_damping).sum() * DT
            net = float(w.sum())
            balance = float(
                net - (potential - sim.initial_potential + end.energy[1] + viscous)
            )
            balances.append(
                dict(
                    ticks=stop - start,
                    shaft_net_j=net,
                    gravity_change_j=float(potential - sim.initial_potential),
                    final_kinetic_j=float(end.energy[1]),
                    viscous_j=float(viscous),
                    residual_j=balance,
                )
            )
        phases.append(
            dict(
                operation=action["operation_id"],
                phase=action["phase"],
                first_tick=first,
                stop_tick=stop,
            )
        )
    assert sim.reference_transport.segments == reference
    q, v, t, w = map(
        np.asarray, (sim.positions, sim.velocities, sim.torques, np.concatenate(work))
    )
    assert (
        len(w) == duty["active_trajectory_steps"]
        and len(phases) == duty["operation_count"]
    )
    np.testing.assert_allclose(
        np.square(t).sum(axis=0) * DT,
        duty["squared_command_integral_nm2_s"],
        rtol=1e-10,
    )
    # Check the segment-level discrete work against modeled gravitational, kinetic and dissipative energy.
    residuals = np.array([s["residual_j"] for s in balances])
    assert np.max(abs(residuals)) < 0.015 and sum(abs(residuals)) < 0.01 * abs(w).sum()
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / "ticks.npz",
        position_rad=q,
        speed_rad_s=v,
        torque_nm=t,
        shaft_work_j=w,
        tool_chords_m=sim.tool_chords,
    )
    acceptance.save(
        out / "work.json",
        dict(
            work_order=name,
            dt_s=DT,
            operations=phases,
            segments=balances,
            traces_sha256=acceptance.digest(out / "ticks.npz"),
            acquisition_sha256={
                p.name: acceptance.digest(p)
                for p in (
                    folder / "result.json",
                    folder / "reference-transport.json",
                    folder / "mechanics.json",
                    source / "drive-duty.json",
                )
            },
            peak_abs_segment_balance_residual_j=float(max(abs(residuals))),
            absolute_shaft_work_j=float(abs(w).sum()),
            summed_abs_discretization_residual_j=float(sum(abs(residuals))),
        ),
    )
    print(name, len(q), "ticks; max energy residual", max(abs(residuals)), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=SOURCES)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        rebuild(args.case, args.output)
    finally:
        REPLAY_MODEL_DIGEST.reset(token)
