"""Trade free-transfer braking travel against frame restraint on identical triggers."""

import json

import mujoco
import numpy as np

from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import delayed_stop
from joint_mount_chd_foundation_dynamics import FOLDER, RootDynamics, groups
from joint_mount_chd_foundation_grip import demand
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_trial import candidate_rack
from twin import DT


def run():
    source = FOLDER / "dynamic-reactions.json"
    samples = FOLDER / "motion-load-traces.npz"
    grip_path = FOLDER / "dynamic-grip.json"
    dynamics = json.loads(source.read_bytes())
    grip = json.loads(grip_path.read_bytes())
    assert digest(samples) == dynamics["trace_sha256"] == grip["trace_sha256"]
    records = dynamics["records"]
    normal = {
        r["case"]["operation"]: r for r in records if r["model"] == "recorded motion"
    }
    chosen = [
        r
        for r in records
        if r["model"] == "powered stop" and r["phase"].split()[0] in ("park", "index")
    ]
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    trial = mujoco.MjData(arm.model)
    static = mujoco.MjData(arm.model)
    root = RootDynamics(layout)
    xy, height, extra = groups()[-1]
    margin = grip["gravity_cg_allowance_nm"]
    out = []
    with np.load(samples) as series:
        q, v, w, p, z = [
            series[k]
            for k in ("q_rad", "v_rad_s", "body_reaction", "flange_m", "tool_axis")
        ]
    # Retain all normal samples and all engaged stops at 180 deg/s².
    keep = np.concatenate(
        [
            np.arange(r["offset"], r["offset"] + r["samples"])
            for r in records
            if r not in chosen
        ]
    )

    def clamp(w, p, z):
        pos = [demand(xy, (height, extra), w, p, z, j, margin, 0.20) for j in range(4)]
        return max(r["lower_n"] for r in pos), max(r["upper_n"] for r in pos)

    held = clamp(w[keep], p[keep], z[keep])
    for rate in (60, 90, 120, 180):
        bodies = []
        flanges = []
        axes = []
        rows = []
        for source_stop in chosen:
            case = source_stop["case"]
            idx = normal[case["operation"]]["offset"] + case["trigger"]
            pos, vel, acc = delayed_stop(q[idx], v[idx], case["delay_ms"], rate)
            arm.previous = None
            arm.closest_mm = arm.minimum_other_mm = 5.0
            arm.minimum_park_gap = arm.minimum_portal_gap = (
                arm.minimum_transmission_gap
            ) = np.inf
            pt = []
            peak = 0.0
            for angles, speed, accel in zip(pos, vel, acc, strict=True):
                trial.qpos[:], trial.qvel[:], trial.qacc[:] = angles, speed, accel
                mujoco.mj_inverse(arm.model, trial)
                drive = trial.qfrc_inverse.copy()
                trial.ctrl[:] = drive
                mujoco.mj_forward(arm.model, trial)
                arm.screen(trial, static)
                bw, _, f, zdir = root.sample(angles, speed, accel)
                bodies.append(bw)
                flanges.append(f)
                axes.append(zdir)
                tips = f + np.array([[0.025], [0.050]]) * zdir
                pt.append(tips)
                lever = np.linalg.norm(
                    np.cross(trial.xaxis, tips[:, None, :] - trial.xanchor), axis=2
                )
                peak = max(peak, (abs(drive) + 10 * lever.max(axis=0) + 0.004).max())
            xyz = np.asarray(pt)
            rows.append(
                dict(
                    phase=source_stop["phase"],
                    **case,
                    ticks=len(pos),
                    stop_duration_s=DT * (len(pos) - 1),
                    max_excursion_mm=1000 * np.linalg.norm(xyz - xyz[0], axis=2).max(),
                    drive_bound_nm=peak,
                    minimum_sampled_fixture_mm=arm.closest_mm,
                    minimum_other_guide_mm=arm.minimum_other_mm,
                    minimum_swept_remote_mm=1000
                    * min(
                        arm.minimum_park_gap,
                        arm.minimum_portal_gap,
                        arm.minimum_transmission_gap,
                    ),
                )
            )
        bounds = clamp(*map(np.asarray, (bodies, flanges, axes)))
        row = dict(
            free_transfer_rate_deg_s2=rate,
            engaged_rate_deg_s2=180,
            cases=len(rows),
            ticks=len(bodies),
            free_only_preload_bounds_n=bounds,
            whole_campaign_preload_bounds_n=[
                max(a, b) for a, b in zip(bounds, held, strict=True)
            ],
            max_travel_mm=max(r["max_excursion_mm"] for r in rows),
            max_time_s=max(r["stop_duration_s"] for r in rows),
            maximum_drive_bound_nm=max(r["drive_bound_nm"] for r in rows),
            minimum_rack_clearance_mm_capped_at_5=min(
                r["minimum_sampled_fixture_mm"] for r in rows
            ),
            records=rows,
        )
        assert row["maximum_drive_bound_nm"] <= 28
        out.append(row)
        print({k: v for k, v in row.items() if k != "records"}, flush=True)
    nominal = grip["summary"]["powered stop"]["groups"]["frame-bolts"][
        "preload_mu_0.20"
    ]["upper_n"]
    assert abs(out[-1]["whole_campaign_preload_bounds_n"][1] - nominal) < 1e-5
    (FOLDER / "stop-rate-comparison.json").write_text(
        json.dumps(
            dict(
                grip_sha256=digest(grip_path),
                fixed_normal_and_engaged_bounds_n=held,
                rows=out,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
