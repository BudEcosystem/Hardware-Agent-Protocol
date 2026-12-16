"""Size separate cabinet power domains against all commissioned, loaded pickup stops."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import numpy as np

from joint_mount_commission import read, save
from joint_mount_motion import BUILD, RUNS, episode
from joint_mount_loaded_stop import LoadedPickup
from joint_mount_stop_study import PROFILES
from kit import Layout
from rack_power import Supply, capture, evaluate
from twin import DT

BASE = BUILD / "dynamic-loads"
OUT = BASE / "power"
SETTINGS = dict(horizon_s=0.8, retained_drive=PROFILES["controlled-180"])
CORNERS = {
    "candidate": Supply(),
    "unregulated": Supply(regulated=False),
    "thin_common_feed": Supply(common_ohm=0.12),
    "missing_J2_reserve": Supply(motor_j=(20, 0.60, 20, 20)),
    "lost_readback": Supply(monitor_window_s=0.24),
    "not_charged": Supply(ready=False),
    "detection_12ms": Supply(prior_s=0.012),
    "detection_60ms": Supply(prior_s=0.060),
}


def trial(label, case):
    OUT.mkdir(exist_ok=True)
    src = episode(label, case)
    r = read(src)
    nom = read(BASE / f"{label}-{case}.json")
    loaded = read(BASE / f"{label}-{case}-loaded.json")
    digest = sha256(src.read_bytes()).hexdigest()
    if nom["source_sha256"] != digest or loaded["source"] != digest:
        raise ValueError("wrong benchmark")
    layout = Layout.read(BUILD / "layout.json")
    specs = []
    curves = []
    offsets = [0]
    for action, m, w in zip(r["arm_moves"], nom["moves"], loaded["rows"], strict=True):
        if action["operation_id"] != m["operation"] or w["operation"] != m["operation"]:
            raise ValueError("wrong move")
        plant = LoadedPickup(layout, w["load"])
        run, tau, v = capture(plant, m["peak_q_deg"], m["peak_v_deg_s"], SETTINGS)
        ref = next(t for t in w["trials"] if t["mode"] == "controlled-180")
        np.testing.assert_allclose(
            run["retained_drive"]["motor_off_s"], ref["motor_off_s"]
        )
        np.testing.assert_allclose(
            run["peak_excursion_mm"]["load_point"],
            ref["contact_excursion_mm"],
            atol=1e-7,
        )
        budgets = {name: evaluate(s, run, tau, v, DT) for name, s in CORNERS.items()}
        healthy = budgets["candidate"]
        # Independent integrated shaft and winding readbacks from the mechanical solver.
        drive = run["retained_drive"]
        for field, refval in (
            ("shaft_positive_j", drive["positive_shaft_work_j"]),
            ("shaft_absorbed_j", -np.array(drive["negative_shaft_work_j"])),
            (
                "cold_copper_j",
                1.5 * 15.7 * np.array(drive["squared_torque_integral_nm2s"]) / 42**2,
            ),
        ):
            np.testing.assert_allclose(healthy[field], refval, rtol=1e-9, atol=1e-11)
        n = round(drive["motor_off_s"] / DT)
        curves.append(np.stack([tau[:n], v[:n]], axis=1))
        offsets.append(offsets[-1] + n)
        specs.append(
            dict(
                operation=m["operation"],
                phase=m["phase"],
                load=w["load"],
                brake_command_s=drive["brake_command_s"],
                motor_off_s=drive["motor_off_s"],
                candidate=healthy,
                failures={name: b["first_failure"] for name, b in budgets.items()},
                prior_12ms_j=budgets["detection_12ms"]["required_motor_j"],
            )
        )
    raw = OUT / f"{label}-{case}.npz"
    np.savez_compressed(
        raw, torque_and_midvelocity=np.concatenate(curves), offsets=offsets, dt=DT
    )
    save(
        OUT / f"{label}-{case}.json",
        dict(
            assembly=layout.identity,
            microscope_source=digest,
            trace_sha256=sha256(raw.read_bytes()).hexdigest(),
            stops=specs,
        ),
    )


def audit():
    rows = []
    cohorts = {}
    for label, cases in RUNS.items():
        for case in cases:
            n = f"{label}-{case}"
            f = OUT / (n + ".npz")
            data = read(OUT / (n + ".json"))
            src = episode(label, case)
            if (
                sha256(f.read_bytes()).hexdigest() != data["trace_sha256"]
                or sha256(src.read_bytes()).hexdigest() != data["microscope_source"]
            ):
                raise ValueError("electrical trace or model episode changed")
            with np.load(f) as raw:
                for r, i, j in zip(
                    data["stops"], raw["offsets"][:-1], raw["offsets"][1:], strict=True
                ):
                    tau, v = raw["torque_and_midvelocity"][i:j].transpose(1, 0, 2)
                    # Joule balance reconstructed per axis from raw torque and speed.
                    work = np.maximum(0, tau * v).sum(axis=0) * DT
                    loss = 1.5 * 15.7 * 1.3 * ((tau / 42) ** 2).sum(axis=0) * DT
                    energy = 75 * (j - i) * DT + work / 0.8 + loss / 0.90
                    np.testing.assert_allclose(
                        energy, r["candidate"]["required_motor_j"], atol=1e-9
                    )
                    if abs((j - i) * DT - r["motor_off_s"]) > 1e-9:
                        raise ValueError("missing powered ticks")
            rows.extend(data["stops"])
            cohorts[n] = len(data["stops"])
    b = [r["candidate"] for r in rows]
    failures = {k: sum(r["failures"][k] is not None for r in rows) for k in CORNERS}
    if (
        failures["candidate"]
        or failures["unregulated"] != len(rows)
        or failures["missing_J2_reserve"] != len(rows)
    ):
        raise ValueError("required positive or negative control failed")
    report = dict(
        stops=len(rows),
        cohorts=cohorts,
        corners={k: asdict(s) for k, s in CORNERS.items()},
        failed_stops=failures,
        peak_motor_j=np.max([v["required_motor_j"] for v in b], axis=0).tolist(),
        peak_simultaneous_motor_j=max(sum(v["required_motor_j"]) for v in b),
        peak_lv_j=max(v["low_voltage_j_from_trigger"] for v in b),
        peak_shaft_absorbed_j=max(sum(v["shaft_absorbed_j"]) for v in b),
        peak_brake_command_s=max(v["brake_command_s"] for v in b),
        peak_motor_off_s=max(v["motor_off_s"] for v in b),
        peak_witness_s=max(v["witness_end_s"] for v in b),
        hold=b[0]["hold"],
        readback=b[0]["readback"],
        peak_12ms_motor_j=np.max([r["prior_12ms_j"] for r in rows], axis=0).tolist(),
    )
    save(OUT / "acceptance.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=[*RUNS, "audit"])
    p.add_argument("case", nargs="?")
    a = p.parse_args()
    if a.label == "audit":
        audit()
    elif a.case in RUNS[a.label]:
        trial(a.label, a.case)
    else:
        p.error("unknown microscope episode")
