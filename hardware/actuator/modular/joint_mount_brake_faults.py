"""Lose each pickup holding brake under both signed extremes of the process wrench."""

import argparse
from hashlib import sha256
import itertools

import mujoco
import numpy as np

from assembly_scan.scan_motion.carriage_camera_installation import guarded_rack
from joint_mount_commission import read, save
from joint_mount_motion import BUILD, RUNS, episode
from joint_mount_loaded_stop import LoadedPickup
from joint_mount_reactions import CONTACT_Z
from joint_mount_stop_study import PROFILES
from kit import Layout
from rack_power import Supply, solve
from rack_stop import StopPath
from stop_drive import RetainedDrive
from twin import Twin, DT

OUT = BUILD / "dynamic-loads/power/brake-faults"
PROFILE = PROFILES["controlled-180"]


def challenge(twin, state, axis, sign, clutch):
    """Extremize holding torque at rest about one joint at the reference stop pose."""
    z = state.site("tcp").xmat.reshape(3, 3)[:, 2]
    points = state.site("tcp").xpos + np.asarray(CONTACT_Z)[:, None] * z
    arm = np.cross(state.xaxis[axis], points - state.xanchor[axis])
    k = int(np.argmax(np.linalg.norm(arm, axis=1)))
    # Axial tool force has no leverage on the roll axis. Numerical roundoff
    # there must not pick an arbitrary 10 N transverse load.
    norm = np.linalg.norm(arm[k])
    force = -sign * 10 * arm[k] / norm if norm > 1e-12 else np.zeros(3)
    couple = -sign * clutch * state.xaxis[axis]
    hold = state.qfrc_bias[axis] + sign * (10 * norm + clutch)
    projected = np.zeros(twin.model.nv)
    mujoco.mj_applyFT(
        twin.model,
        state,
        force,
        couple,
        points[k],
        twin.model.body("flange").id,
        projected,
    )
    np.testing.assert_allclose(state.qfrc_bias[axis] - projected[axis], hold, atol=1e-9)
    return dict(
        contact_mm=float(1000 * CONTACT_Z[k]),
        force_n=force.tolist(),
        couple_nm=couple.tolist(),
        hold_nm=float(hold),
    )


def cases(label, case):
    src = episode(label, case)
    actual = read(src)
    nominal = read(BUILD / "dynamic-loads" / f"{label}-{case}.json")
    layout = Layout.read(BUILD / "layout.json")
    digest = sha256(src.read_bytes()).hexdigest()
    if (
        digest != nominal["source_sha256"]
        or layout.identity != nominal["layout"]
        or not actual["passed"]
    ):
        raise ValueError("commissioned motion or layout changed")
    return src, actual, nominal, layout, digest


def integrate(
    rack,
    motion,
    cmd,
    load,
    axis,
    dt,
    backup=None,
    mass_layout=None,
    control_period_s=None,
    interval_feedforward=False,
    reaction_preview=False,
    accel_deg_s2=None,
):
    plant = LoadedPickup(mass_layout or rack.layout, load)
    phase, _, knob = cmd["phase"].partition(" ")
    if phase in ("insert", "withdraw"):
        rack.arbor_roll[knob] = cmd["target"][-1]
    path = StopPath(rack, knob if phase == "turn" else None)
    contact = None
    peak_drift = 0.0
    pose_history = []
    last_effort = None
    between_samples = 0

    def inspect(q, v, a, effort):
        nonlocal contact, peak_drift, last_effort, between_samples
        n = len(pose_history)
        if control_period_s is not None and effort is not None:
            if n % round(control_period_s / dt) and np.any(effort):
                np.testing.assert_array_equal(effort, last_effort)
                between_samples += 1
            last_effort = effort.copy()
        t = n * dt
        pose_history.append(q[axis])
        path.observe(q, t)
        if path.failure is None:
            point = plant.load_point(path.data)
            if contact is None:
                contact = point.copy()
            peak_drift = max(peak_drift, 1000 * np.linalg.norm(point - contact))

    avail = [a != axis for a in range(4)]
    settings = dict(
        retained_drive=PROFILE, brake_available=avail, horizon_s=1.05, step_s=dt
    )
    if control_period_s is not None:
        settings["retained_drive"] = dict(
            PROFILE,
            control_period_s=control_period_s,
            interval_feedforward=interval_feedforward,
            reaction_preview=reaction_preview,
        )
    if accel_deg_s2 is not None:
        settings["retained_drive"] = dict(
            settings["retained_drive"], accel_deg_s2=accel_deg_s2
        )
    if backup is not None:
        settings["independent_brake"] = dict(axis=axis, **backup)
    r = solve(
        plant, motion["peak_q_deg"], motion["peak_v_deg_s"], settings, Supply(), inspect
    )
    final = np.radians(r["final_position_deg"])
    inspect(final, None, None, None)
    drive = r["retained_drive"]
    budget = r["electrical_reserve"]
    t_off = drive["motor_off_s"]
    q_at_off = pose_history[round(t_off / dt)]
    last_valid_index = path.samples - 1
    drift = (
        np.max(
            np.abs(
                np.asarray(pose_history[round(t_off / dt) : last_valid_index + 1])
                - q_at_off
            )
        )
        if last_valid_index >= round(t_off / dt)
        else None
    )
    return dict(
        step_s=dt,
        **({"reaction_preview": True} if reaction_preview else {}),
        brake_command_s=drive["brake_command_s"],
        saturation_s=drive["torque_saturation_s"],
        peak_motor_nm=drive["peak_drive_torque_nm"],
        **({"interval_feedforward": True} if interval_feedforward else {}),
        **(
            {
                "control_period_s": drive["control_period_s"],
                "powered_intermediate_ticks_checked": between_samples,
            }
            if control_period_s is not None
            else {}
        ),
        off_s=t_off,
        transfer=drive["release_reason"],
        electrical_failure=budget["first_failure"],
        motor_required_j=budget["required_motor_j"],
        geometry_failure=path.failure,
        valid_samples=path.samples,
        peak_valid_contact_excursion_mm=float(peak_drift),
        valid_failed_axis_drift_after_off_deg=(
            float(np.degrees(drift)) if drift is not None else None
        ),
        final_speed_deg_s=r["final_speed_deg_s"],
        settled_from_s=r["settled_from_s"],
        brake=r.get("independent_brake"),
    )


def run(label, case, axis):
    src, actual, nom, layout, digest = cases(label, case)
    rack = guarded_rack(
        BUILD / "scanner-route/scene.npz", src.parents[1] / "acquisition"
    )(layout)
    twin = Twin(layout)
    rows = []
    for motion, cmd in zip(nom["moves"], actual["arm_moves"], strict=True):
        assert (
            cmd["operation_id"] == motion["operation"]
            and cmd["lease"]
            and cmd["state"] == "completed"
        )
        ramp = RetainedDrive(
            twin,
            np.radians(motion["peak_q_deg"]),
            np.radians(motion["peak_v_deg_s"]),
            **PROFILE,
        )
        q, _, _ = ramp.reference(ramp.duration)
        state = twin.state(np.degrees(q))
        for sign in (-1, 1):
            load = challenge(twin, state, axis, sign, nom["clutch_nm"])
            result = integrate(rack, motion, cmd, load, axis, DT)
            rows.append(
                dict(
                    operation=motion["operation"],
                    phase=motion["phase"],
                    axis=axis + 1,
                    sign=sign,
                    reference_deg=np.degrees(q).tolist(),
                    load=load,
                    **result,
                )
            )
    OUT.mkdir(parents=True, exist_ok=True)
    save(
        OUT / f"{label}-{case}-J{axis+1}.json",
        dict(assembly=layout.identity, episode=digest, rows=rows),
    )


def audit():
    result = {}
    for axis in range(1, 5):
        rows = []
        for label, names in RUNS.items():
            for case in names:
                _, _, nom, layout, digest = cases(label, case)
                data = read(OUT / f"{label}-{case}-J{axis}.json")
                assert data["episode"] == digest and data["assembly"] == layout.identity
                expected = list(
                    itertools.product([m["operation"] for m in nom["moves"]], [-1, 1])
                )
                assert [(r["operation"], r["sign"]) for r in data["rows"]] == expected
                rows.extend(data["rows"])
        assert all(
            r["axis"] == axis
            and r["transfer"] == "supply-exhausted"
            and r["electrical_failure"]
            for r in rows
        )
        fails = [r for r in rows if r["geometry_failure"] is not None]
        worst = max(rows, key=lambda r: abs(r["load"]["hold_nm"]))
        result[f"J{axis}"] = dict(
            trials=len(rows),
            geometry_violations=len(fails),
            electrical_refusals=len(rows),
            loss_range_s=[min(r["off_s"] for r in rows), max(r["off_s"] for r in rows)],
            earliest_geometry_failure=(
                min(fails, key=lambda r: r["geometry_failure"]["time_s"])
                if fails
                else None
            ),
            max_abs_static_nm=abs(worst["load"]["hold_nm"]),
            limiting_static=worst,
            max_valid_after_off_deg=max(
                r["valid_failed_axis_drift_after_off_deg"] or 0 for r in rows
            ),
            within_geometry_but_no_rest=sum(
                r["geometry_failure"] is None and r["settled_from_s"] is None
                for r in rows
            ),
        )
    save(OUT / "acceptance.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=[*RUNS, "audit"])
    p.add_argument("case", nargs="?")
    p.add_argument("joint", type=int, nargs="?", choices=range(1, 5))
    a = p.parse_args()
    if a.label == "audit":
        audit()
    elif a.case in RUNS[a.label] and a.joint:
        run(a.label, a.case, a.joint - 1)
    else:
        p.error("choose an episode and joint")
