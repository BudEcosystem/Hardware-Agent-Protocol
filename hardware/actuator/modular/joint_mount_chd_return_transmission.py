"""Compare signed knob lag with the shaft, terminal slot and drag terms from the fitted rig."""

import math
from pathlib import Path

from joint_mount_chd_strip_audit import ROOT, read
from joint_mount_chd_return_trial import DEST
from joint_mount_chd_tilt_bench import write_json


def decompose(case):
    live = read(ROOT / case / "result.json")
    drive = live["transmission"]["shafts"]
    shafts = drive["axes"]
    summary = {}
    last = {k: 0.0 for k in shafts}
    moves = []
    for k, s in shafts.items():
        p = s["parameters"]
        play = math.degrees(p["half_play_rad"])
        windup = math.degrees(p["dial_drag_nm"] / p["stiffness_nm_rad"])
        summary[k] = dict(
            shaft_half_play_deg=play - drive["pin_half_play_deg"],
            pin_half_play_deg=drive["pin_half_play_deg"],
            stiffness_nm_rad=p["stiffness_nm_rad"],
            drag_nm=p["dial_drag_nm"],
            windup_deg=windup,
            settled_lag_deg=play + windup,
            accumulated_limiter_slip_deg=s["accumulated_slip_deg"],
        )
    for c in live["calls"]:
        if c["name"] != "turn_knob":
            continue
        r = c["result"]
        k = r["knob"]
        x = r["shaft_deg"]
        delta = x - last[k]
        last[k] = x
        predicted = math.copysign(summary[k]["settled_lag_deg"], delta)
        actual = x - r["dial_deg"]
        moves.append(
            dict(
                axis=k,
                target_deg=c["args"]["target_deg"],
                shaft_deg=x,
                dial_deg=r["dial_deg"],
                shaft_command_error_deg=x - c["args"]["target_deg"],
                stroke_deg=delta,
                predicted_lag_deg=predicted,
                observed_lag_deg=actual,
                residual_deg=actual - predicted,
                full_flank=abs(delta) > 2 * abs(predicted) + 0.1,
            )
        )
    return dict(case=case, axes=summary, moves=moves)


def report(cases):
    rows = [decompose(case) for case in cases]
    moves = [v for r in rows for v in r["moves"] if v["full_flank"]]
    sample = rows[0]["axes"]["focus"]
    radius_diameter = 4.6
    options = []
    for base_half_deg, pin_half_deg in ((0, 0), (0.025, 0.025), (0.035, 0.035)):
        free = 0.1 - base_half_deg - pin_half_deg
        options.append(
            dict(
                shaft_half_deg=base_half_deg,
                pin_half_deg=pin_half_deg,
                pin_diametral_difference_mm=radius_diameter
                * math.tan(math.radians(pin_half_deg)),
                min_torsional_stiffness_nm_rad=sample["drag_nm"] / math.radians(free),
            )
        )
    result = dict(
        episodes=rows,
        full_flank_strokes=len(moves),
        smaller_strokes=sum(len(r["moves"]) for r in rows) - len(moves),
        max_abs_lag_residual_deg=max(abs(v["residual_deg"]) for v in moves),
        max_abs_shaft_command_error_deg=max(
            abs(v["shaft_command_error_deg"]) for v in moves
        ),
        hypothetical_same_0_1_deg_mechanical_allocations=options,
    )
    write_json(DEST / "shaft-readback.json", result)
    return result
