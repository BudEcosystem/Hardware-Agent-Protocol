"""Estimate powered stopping torque from measured simulation trajectory speeds."""

import json
import mujoco
import numpy as np
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_trial import candidate_scene
from twin import Twin, DT


def run():
    folder = OUT / "simulation/13000"
    episode = folder / "live-bead/result.json"
    result = json.loads(episode.read_bytes())
    layout = CandidateLayout.read(folder / "layout.json")
    if not result["passed"] or result["assembly"] != layout.identity:
        raise ValueError("source episode and stop model differ")
    stations = result["station_angles_deg"]

    class Recorder(Twin):
        def build_scene(self, installed):
            return candidate_scene(installed, stations)

        def screen(self, data, static):
            states.append((data.qpos.copy(), data.qvel.copy()))

    arm = Recorder(layout)
    start = np.zeros(layout.axes)
    d = mujoco.MjData(arm.model)
    rate = np.deg2rad(180)
    observations = iter(result["motion_bursts"])
    error = 0.0
    records = []
    total = 0
    count = 0
    for op in result["arm_moves"]:
        assert op["state"] == "completed" and op["lease"]
        states = []
        end = arm.move(start, op["target"], sensor_tracking=True)
        start = np.rad2deg(end.qpos)
        states = np.asarray(states)
        total += len(states)
        if op["phase"].startswith("turn "):
            burst = next(observations)
            assert op["phase"] == "turn " + burst["knob"]
            for sample in burst["observations"]:
                wrist = np.rad2deg(states[sample["wrist_sample"], 0, -1])
                error = max(error, abs(wrist - sample["wrist_deg"]))
                count += 1
        idx = int(np.argmax(abs(states[:, 1]).max(axis=1)))
        q, v = states[idx]
        duration = float(np.max(abs(v)) / rate)
        steps = max(1, int(np.ceil(duration / DT)))
        duration = steps * DT
        acceleration = -v / duration
        peak = np.zeros(layout.axes)
        first = None
        for k in range(steps + 1):
            t = k * DT
            d.qpos[:] = q + t * v + 0.5 * t * t * acceleration
            d.qvel[:] = v + t * acceleration
            d.qacc[:] = acceleration if k < steps else 0
            mujoco.mj_inverse(arm.model, d)
            site = d.site("tcp")
            at = (
                site.xpos + np.array([[0.025], [0.050]]) * site.xmat.reshape(3, 3)[:, 2]
            )
            lever = np.linalg.norm(np.cross(d.xaxis, at[:, None] - d.xanchor), axis=2)
            peak = np.maximum(
                peak, abs(d.qfrc_inverse) + 10 * lever.max(axis=0) + 0.004
            )
            if first is None:
                first = at.copy()
        records.append(
            dict(
                operation=op["operation_id"],
                phase=op["phase"],
                start_sample=idx,
                peak_speed_deg_s=float(np.rad2deg(abs(v).max())),
                time_s=duration,
                loaded_drive_bound_nm=peak.tolist(),
                endpoint_excursion_mm=float(
                    np.linalg.norm(at - first, axis=1).max() * 1000
                ),
            )
        )
    if (
        next(observations, None) is not None
        or count != 184
        or error > 1e-7
        or total + 1 != result["screened_states"]
    ):
        raise ValueError(
            f"trajectory replay differs: {total} states, {count} frames, {error} deg"
        )
    report = dict(
        assembly=layout.identity,
        episode=digest(episode),
        profile=digest(folder / "profile.json"),
        ticks=total,
        modeled_drive_stop=True,
        assumed_common_deceleration_deg_s2=180,
        sample_s=DT,
        force_bound_n=10,
        tool_offsets_mm=[25, 50],
        couple_bound_nm=0.004,
        inertia_kgm2=arm.model.dof_armature.tolist(),
        moving_shutters=count,
        max_wrist_replay_error_deg=error,
        peak_loaded_drive_bound_nm=np.max(
            [r["loaded_drive_bound_nm"] for r in records], axis=0
        ).tolist(),
        moves=records,
    )
    (folder / "powered-stop.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["peak_loaded_drive_bound_nm"], flush=True)


if __name__ == "__main__":
    run()
