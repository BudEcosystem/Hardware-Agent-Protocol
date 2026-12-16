"""Map blind-socket stopping horizons to recorded insertions and loaded drive replays."""

import json

import mujoco
import numpy as np

from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import DEST, FOLDER
from joint_mount_chd_foundation_dynamics import FOLDER as FOUNDATION, RUN
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_stop_feedback import powered_run
from joint_mount_chd_trial import candidate_rack, candidate_scene, foundation_matrices
from pickup_dimensions import RADIUS, HEIGHT
from pickup_rack import radial

CONTROL_MS = 4
STEP = 0.002


def rigid_crossing(model, angle, q, v):
    """Earliest 4 ms command delay whose ideal terminal pose bottoms any socket."""
    data = mujoco.MjData(model)
    axis = radial(angle)
    tip = (RADIUS - 18.15) * axis + [0, 0, HEIGHT]
    site = data.site("tcp")
    unit_z = site.xmat.reshape(3, 3)[:, 2]
    travel = np.maximum(1, np.ceil(abs(v).max(axis=1) / np.deg2rad(180) / STEP))
    stop_offset = v * (travel[:, None] * STEP / 2)

    def gaps(delay):
        values = []
        for state in q + v * (delay / 1000) + stop_offset:
            data.qpos[:] = state
            mujoco.mj_kinematics(model, data)
            tilt = np.sqrt(max(0, 1 - np.clip(unit_z @ axis, -1, 1) ** 2))
            values.append((tip - site.xpos * 1000) @ unit_z - 40 - 2.5 * tilt)
        return np.asarray(values)

    minima = []
    for delay in range(0, 601, CONTROL_MS):
        clearance = gaps(delay)
        trigger = int(clearance.argmin())
        minima.append(
            dict(delay_ms=delay, floor_mm=float(clearance[trigger]), trigger=trigger)
        )
        if clearance[trigger] <= 0:
            if not delay:
                raise ValueError("rigid socket bottoms even with zero delay")
            return trigger, minima
    raise ValueError("no rigid socket crossing on this grid")


def run():
    layout = CandidateLayout.read(FOLDER / "layout.json")
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    episode = json.loads((RUN / "result.json").read_bytes())
    motion = json.loads((FOUNDATION / "dynamic-reactions.json").read_bytes())
    path = FOUNDATION / "motion-load-traces.npz"
    assert motion["trace_sha256"] == digest(path) and motion[
        "episode_sha256"
    ] == digest(RUN / "result.json")
    model = mujoco.MjModel.from_xml_string(candidate_scene(layout, arm.stations)[0])
    mount = foundation_matrices()
    reg = HomeRegistration(layout, mount)
    cases = []
    with np.load(path) as trace:
        allq, allv = trace["q_rad"], trace["v_rad_s"]
    for row in motion["records"]:
        if row["model"] != "recorded motion" or not row["phase"].startswith("insert "):
            continue
        name = row["phase"].split()[1]
        op = row["case"]["operation"]
        assert episode["arm_moves"][op]["phase"] == row["phase"]
        start = row["offset"]
        section = slice(start, start + row["samples"])
        q, v = allq[section], allv[section]
        k, grid = rigid_crossing(model, arm.stations[name], q, v)
        previous = [
            x for x in episode["arm_moves"][:op] if x["phase"] == "withdraw " + name
        ]
        shaft_deg = previous[-1]["target"][-1] if previous else 0.0
        case = dict(
            arbor_deg=shaft_deg,
            previous_withdrawal=previous[-1]["operation_id"] if previous else None,
            knob=name,
            operation=op,
            operation_id=episode["arm_moves"][op]["operation_id"],
            sampled_triggers=len(q),
            rigid_delay_sweep=grid,
            selected_trigger=k,
            start_deg=np.degrees(q[k]).tolist(),
            velocity_deg_s=np.degrees(v[k]).tolist(),
            drive_replays=[],
        )
        cases.append(case)
        print(name, op, k, grid[-2:], flush=True)

    # Use all five source operations, including the repeat visit to focus.
    # Refinement brackets the first sampled sign change near the rigid estimate.
    for c in cases:
        name = c["knob"]
        arm.arbor_roll[name] = c["arbor_deg"]
        cache = {}

        def trial(delay, step):
            key = delay, step
            if key in cache:
                return cache[key]
            r = powered_run(
                arm,
                c["start_deg"],
                c["velocity_deg_s"],
                dict(
                    knob=name,
                    stop_delay_ms=delay,
                    local_expiry_ms=None,
                ),
                step_s=step,
                foundation=mount,
                registration=reg,
            )
            if r["phase_failure"] and r["phase_failure"]["violations"] != [
                "socket_floor"
            ]:
                raise ValueError(
                    f"another failure controls {name}: {r['phase_failure']}"
                )
            data = dict(
                delay_ms=delay,
                step_ms=1000 * step,
                settled=r["powered_rest"],
                failure=r["phase_failure"],
                floor_mm=r["min_floor_margin_mm"],
                peak_lateral_mm=r["peak_lateral_mm"],
                peak_drive_nm=r["peak_drive_nm"],
                residual_nm=r["load_residual_nm"],
                cad_witnesses=r["cad_witnesses"],
                encoder_span=r["encoder_count_span"],
            )
            cache[key] = data
            c["drive_replays"].append(data)
            return data

        centre = c["rigid_delay_sweep"][-1]["delay_ms"]
        safe = centre
        while not trial(safe, STEP)["settled"]:
            safe -= CONTROL_MS
        fault = safe + CONTROL_MS
        while trial(fault, STEP)["settled"]:
            safe, fault = fault, fault + CONTROL_MS
        c["loaded_edge_ms"] = [safe, fault]
        for dt in (0.001,):
            assert trial(safe, dt)["settled"] and trial(fault, dt)["failure"]
        assert trial(20, STEP)["settled"]
        print(name, c["operation"], "loaded edge", safe, fault, flush=True)
    (DEST / "delay-window.json").write_text(
        json.dumps(
            dict(
                assembly=layout.identity,
                episode_sha256=motion["episode_sha256"],
                traces_sha256=digest(path),
                foundation_sha256=digest(FOUNDATION / "elasticity.json"),
                control_ms=CONTROL_MS,
                cases=cases,
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
