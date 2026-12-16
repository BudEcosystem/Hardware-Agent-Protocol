"""Reintegrate the limiting process wrench and check the pickup, shafts and parked portal."""

import argparse
from hashlib import sha256
import json

import mujoco
import numpy as np

from assembly_scan.scan_motion.carriage_camera_installation import guarded_rack
from joint_mount_motion import BUILD, episode
from joint_mount_reactions import Instrument, R, shares
from joint_mount_stop_study import PROFILES
from kit import Layout
from power_cut import simulate
from twin import DT, Twin


class LoadedPickup(Twin):
    def __init__(self, layout, challenge):
        self.contact_z = challenge["contact_mm"] / 1000
        self.couple = np.array(challenge["couple_nm"])
        super().__init__(layout, tool_force_n=challenge["force_n"])
        self.loaded = self.loaded or bool(np.any(self.couple))

    def load_point(self, d):
        site = d.site("tcp")
        return site.xpos + self.contact_z * site.xmat.reshape(3, 3)[:, 2]

    def world_wrench(self, d):
        return self.tool_force_n, self.couple


def check_stop(
    rack, observer, motion, command, load, mode, *, supply=None, brakes=True, dt=DT
):
    plant = LoadedPickup(rack.layout, load)
    d = mujoco.MjData(rack.model)
    static = mujoco.MjData(rack.model)
    phase, _, knob = command["phase"].partition(" ")
    if phase in ("insert", "withdraw"):
        rack.arbor_roll[knob] = command["target"][-1]
    token = rack.driving.set(knob if phase == "turn" else None)
    states = []
    first_failure = None
    rack.previous = None

    def geometry(q):
        nonlocal first_failure
        if first_failure is not None:
            return
        d.qpos[:] = q
        mujoco.mj_forward(rack.model, d)
        try:
            rack.screen(d, static)
        except ValueError as exc:
            first_failure = dict(
                time_s=len(states) * dt, reason=str(exc), q_deg=np.degrees(q).tolist()
            )

    def observe(q, v, a, ctrl):
        geometry(q)
        states.append((q, v, a))

    retained = PROFILES[mode]
    if supply is not None:
        retained = {**retained, "power_available_s": supply}
    try:
        stop = simulate(
            plant,
            motion["peak_q_deg"],
            motion["peak_v_deg_s"],
            retained_drive=retained,
            brake_available=brakes,
            horizon_s=0.8,
            observe_step=observe,
            step_s=dt,
        )
        geometry(np.radians(stop["final_position_deg"]))
    finally:
        rack.driving.reset(token)
    # For the actual integrated force and couple, add the exact local process
    # wrench to each measured inertial cut, through its actual point of application.
    forces = []
    for q, v, a in states:
        wrench = observer.observe(q, v, a).copy()
        od = observer.data
        loc = plant.load_point(od)
        axes = od.site_xmat[observer.sites].reshape(-1, 3, 3)
        torques = (
            np.cross(loc - od.site_xpos[observer.sites], plant.tool_force_n)
            + plant.couple
        )
        wrench[:, :3] += plant.tool_force_n @ axes
        wrench[:, 3:] += np.einsum("ij,ijk->ik", torques, axes)
        forces.append(wrench)
    w = np.array(forces)
    posts = shares(w[..., :3], w[..., 3:], radius_m=R)
    last_valid = (
        len(states) if first_failure is None else round(first_failure["time_s"] / dt)
    )
    valid = posts[:last_valid]
    motor = stop.get("retained_drive") or {}
    return dict(
        mode=mode,
        step_s=dt,
        supply_s=supply,
        brakes_available=brakes,
        geometry_failure=first_failure,
        evaluated_ticks=len(states),
        valid_force_ticks=len(valid),
        maximum_valid_post_separation_n=float(valid[..., 2].max())
        if len(valid)
        else None,
        settled_from_s=stop["settled_from_s"],
        final_speed_deg_s=stop["final_speed_deg_s"],
        final_position_deg=stop["final_position_deg"],
        flange_excursion_mm=stop["peak_excursion_mm"]["flange"],
        contact_excursion_mm=stop["peak_excursion_mm"]["load_point"],
        peak_motor_nm=max(stop["peak_motor_torque_nm"]),
        saturation_s=motor.get("torque_saturation_s"),
        transfer=motor.get("release_reason"),
        motor_off_s=motor.get("motor_off_s"),
    )


def run(label, case, step_study=False):
    src = episode(label, case)
    r = json.loads(src.read_bytes())
    root = BUILD / "dynamic-loads"
    nominal = json.loads((root / (label + "-" + case + ".json")).read_bytes())
    if nominal["source_sha256"] != sha256(src.read_bytes()).hexdigest():
        raise ValueError("motion source changed")
    layout = Layout.read(BUILD / "layout.json")
    rack = guarded_rack(
        BUILD / "scanner-route/scene.npz", src.parents[1] / "acquisition"
    )(layout)
    sensor = Instrument(layout)
    if step_study:
        i = next(
            i for i, r in enumerate(nominal["moves"]) if r["phase"] == "insert focus"
        )
        mot, cmd = nominal["moves"][i], r["arm_moves"][i]
        load = mot["stops"]["controlled-240"]["adverse_load"]
        trials = []
        for name, mode, kwargs in (
            ("motor off", "power-loss", {}),
            ("retained", "controlled-180", {}),
            ("early loss", "controlled-180", {"supply": 0.004}),
            (
                "second brake unavailable",
                "controlled-180",
                {"brakes": [True, False, True, True]},
            ),
        ):
            for dt in (0.002, 0.001, 0.0005):
                trials.append(
                    dict(
                        case=name,
                        **check_stop(
                            rack, sensor, mot, cmd, load, mode, dt=dt, **kwargs
                        ),
                    )
                )
        (root / "step-sensitivity.json").write_text(
            json.dumps(
                dict(operation=cmd["operation_id"], load=load, trials=trials),
                indent=2,
                allow_nan=False,
            )
            + "\n"
        )
        return
    rows = []
    for mot, cmd in zip(nominal["moves"], r["arm_moves"], strict=True):
        if mot["operation"] != cmd["operation_id"]:
            raise ValueError("wrong move")
        load = mot["stops"]["controlled-240"]["adverse_load"]
        checks = [
            check_stop(rack, sensor, mot, cmd, load, mode)
            for mode in ("power-loss", "controlled-180", "controlled-240")
        ]
        rows.append(
            dict(
                operation=mot["operation"], phase=mot["phase"], load=load, trials=checks
            )
        )
    path = root / (label + "-" + case + "-loaded.json")
    path.write_text(
        json.dumps(
            dict(layout=layout.identity, source=nominal["source_sha256"], rows=rows),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


def replay_hms():
    root = BUILD / "dynamic-loads"
    source = episode("second", "bead")
    commands = {
        r["operation_id"]: r for r in json.loads(source.read_bytes())["arm_moves"]
    }
    layout = Layout.read(BUILD / "layout.json")
    rack = guarded_rack(
        BUILD / "scanner-route/scene.npz", source.parents[1] / "acquisition"
    )(layout)
    instrument = Instrument(layout)
    results = {}
    for name in (
        "supervised-stop",
        "short-supply",
        "verified-stop",
        "early-supply-verified",
        "late-supply-verified",
    ):
        case = json.loads((root / name / "result.json").read_bytes())
        start = case["integration"]
        motion = dict(
            peak_q_deg=start["start_deg"], peak_v_deg_s=start["velocity_deg_s"]
        )
        observed = case["observation"]
        result = check_stop(
            rack,
            instrument,
            motion,
            commands[case["source_operation"]],
            case["applied_load"],
            "controlled-180",
            supply=case["settings"]["retained_drive"]["power_available_s"],
        )
        np.testing.assert_allclose(
            result["final_position_deg"],
            start["result"]["final_position_deg"],
            atol=1e-7,
            rtol=0,
        )
        if result["transfer"] != observed["drive_transfer"] or bool(
            result["geometry_failure"]
        ) != bool(observed["first_failure"]):
            raise ValueError("stop transfer or obstruction did not replay")
        if result["geometry_failure"]:
            failure = result["geometry_failure"]
            np.testing.assert_allclose(
                failure["q_deg"], observed["first_failure"]["q_deg"], atol=1e-7, rtol=0
            )
            if (
                failure["reason"] != observed["first_failure"]["reason"]
                or abs(failure["time_s"] - observed["first_failure"]["time_s"]) > 1e-9
            ):
                raise ValueError("stop contact does not match recorded location")
        results[name] = result
    (root / "stop-replay.json").write_text(
        json.dumps(results, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", nargs="?")
    p.add_argument("case", nargs="?")
    p.add_argument("--step-study", action="store_true")
    p.add_argument("--replay-hms", action="store_true")
    a = p.parse_args()
    if a.replay_hms:
        replay_hms()
    elif a.label and a.case:
        run(a.label, a.case, a.step_study)
    else:
        p.error("supply an installation and specimen, or --replay-hms")
