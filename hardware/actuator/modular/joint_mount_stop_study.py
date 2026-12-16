"""Compare peak-speed stops with each measured pickup operation and its full operating trajectory."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import numpy as np

from joint_mount_motion import BUILD, episode
from joint_mount_reactions import Instrument, station_loads
from kit import Layout
from power_cut import simulate
from twin import Twin, DT

METRICS = ("separation_n", "compression_n", "shear_bound_n")
PROFILES = {
    "power-loss": None,
    **{
        f"controlled-{a}": dict(accel_deg_s2=a, power_available_s=0.85)
        for a in (48, 120, 180, 240)
    },
}


def score(observer, states, clutch):
    forces, levers, inverse, arms = observer.batch(states[:, :3])
    loads = station_loads(forces, levers, 10.0, clutch)
    # Check each simulated post end. Report the worst individual station at each cut type.
    worst = {}
    for parity, end in enumerate(("rear", "upper")):
        worst[end] = {}
        for col, name in enumerate(METRICS):
            sub = loads[:, parity::2, :, col]
            k, j, s = np.unravel_index(np.argmax(sub), sub.shape)
            worst[end][name] = dict(
                value=float(sub[k, j, s]),
                module=observer.modules[j] + 1,
                station=int(s + 1),
                time_s=k * DT,
                q_deg=np.degrees(states[k, 0]).tolist(),
                v_deg_s=np.degrees(states[k, 1]).tolist(),
            )
    return worst, inverse, arms


def run(cache, label, case, out):
    src = episode(label, case)
    r = json.loads(src.read_bytes())
    with np.load(cache / (label + "-" + case + ".npz")) as db:
        source = sha256(src.read_bytes()).hexdigest()
        if source != str(db["source"]) or float(db["dt"]) != DT:
            raise ValueError("wrong source trace")
        offsets = db["offsets"]
        data = db["states"].reshape(-1, 4, 4)
        markers = dict(
            checked_moving_images=int(db["observations"]),
            max_wrist_error_deg=float(db["max_wrist_error_deg"]),
        )
    if len(data) + 1 != r["screened_states"] or len(offsets) != len(r["arm_moves"]) + 1:
        raise ValueError("incomplete trajectory")
    layout = Layout.read(BUILD / "layout.json")
    twin = Twin(layout)
    obs = Instrument(layout)
    clutch = max(
        abs(axis["peak_limiter_nm"])
        for axis in r["transmission"]["shafts"]["axes"].values()
    )
    records = []
    for i, cmd in enumerate(r["arm_moves"]):
        segment = data[offsets[i] : offsets[i + 1]]
        # Inject one stop per operation at the maximum absolute joint speed.
        peak = int(np.argmax(np.max(np.abs(segment[:, 1]), axis=-1)))
        q, v = np.degrees(segment[peak, :2])
        worst, inverse, arms = score(obs, segment, clutch)
        error = float(np.max(np.abs(inverse - segment[:, 3])))
        if error > 1e-5:
            raise ValueError(
                f"split-body inverse dynamics differs from controller: {error}"
            )
        row = dict(
            operation=cmd["operation_id"],
            phase=cmd["phase"],
            nominal_ticks=len(segment),
            peak_speed_sample=peak,
            peak_q_deg=q.tolist(),
            peak_v_deg_s=v.tolist(),
            inverse_torque_error_nm=error,
            nominal_worst=worst,
            nominal_loaded_motor_bound_nm=float(
                np.max(np.abs(inverse) + 10 * arms.max(axis=1) + clutch)
            ),
            stops={},
        )
        for profile, setting in PROFILES.items():
            samples = []
            stop = simulate(
                twin,
                q,
                v,
                horizon_s=0.8,
                retained_drive=setting,
                observe_step=lambda *state: samples.append(state),
            )
            if not stop["completed_horizon"]:
                raise ValueError("incomplete stop trace")
            samples = np.asarray(samples)
            worst, _, arms = score(obs, samples, clutch)
            challenge = None
            if setting is not None:
                retained = stop["retained_drive"]
                gate = retained["brake_command_s"]
                drive_ticks = np.arange(len(samples)) * DT < (
                    gate if gate is not None else 0.8
                )
                bound = (
                    np.abs(samples[drive_ticks, 3])[:, None, :]
                    + 10 * arms[drive_ticks]
                    + clutch
                )
                k, p, j = np.unravel_index(np.argmax(bound), bound.shape)
                obs.observe(*samples[k, :3])
                d = obs.data
                axis = d.xaxis[j]
                z = (0.025, 0.05)[p]
                point = (
                    d.site_xpos[obs.flange]
                    + z * d.site_xmat[obs.flange].reshape(3, 3)[:, 2]
                )
                direction = np.cross(axis, point - d.xanchor[j])
                sign = np.sign(samples[k, 3, j]) or 1
                challenge = dict(
                    value_nm=float(bound[k, p, j]),
                    axis=int(j + 1),
                    time_s=float(k * DT),
                    contact_mm=z * 1000,
                    force_n=(
                        -10 * sign * direction / max(np.linalg.norm(direction), 1e-15)
                    ).tolist(),
                    couple_nm=(-clutch * sign * axis).tolist(),
                )
            row["stops"][profile] = dict(
                worst=worst,
                ticks=len(samples),
                peak_drift_deg=float(stop["max_drift_deg"]),
                tool_excursion_mm=float(stop["peak_excursion_mm"]["load_point"]),
                settled_from_s=stop["settled_from_s"],
                peak_motor_nm=max(stop["peak_motor_torque_nm"]),
                adverse_load=challenge,
                peak_brake_nm=max(stop["peak_brake_torque_nm"]),
                work_j=sum(stop["brake_work_j"]),
                retained_drive=stop.get("retained_drive"),
            )
        records.append(row)
    out.mkdir(parents=True, exist_ok=True)
    (out / (label + "-" + case + ".json")).write_text(
        json.dumps(
            dict(
                source_sha256=source,
                layout=layout.identity,
                source_ticks=len(data),
                clutch_nm=clutch,
                **markers,
                moves=records,
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path)
    p.add_argument("label")
    p.add_argument("case")
    p.add_argument("--out", type=Path, default=BUILD / "dynamic-loads")
    a = p.parse_args()
    run(a.cache, a.label, a.case, a.out)
