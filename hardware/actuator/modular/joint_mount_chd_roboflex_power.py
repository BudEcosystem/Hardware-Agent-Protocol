"""Electrical sensitivity of the installed HELU home runs on the CHD-20 pickup."""

import argparse
import csv
import json
import math
import re
from dataclasses import replace
from pathlib import Path

import numpy as np

from joint_mount_chd_terminal_bus import STUDY, analyze, digest, routes, simulate

HARNESS = (
    STUDY
    / "terminals/mechanics/post-clamp/cable-spans/root/cabinet/guided/roboflex-25469"
)
CORE_OHM_M = 0.0195
ALPHA = 0.00393
SOURCE_OHM = 0.010  # Same sourcing slope as the motion netlist.
CONTACT_COUNT = 4  # Two conductor interfaces at each feed-through block.


def copper_loop_per_m(temp_c):
    return 2 * CORE_OHM_M * (1 + ALPHA * (temp_c - 20))


def load_case(lengths, amps, temp_c, contact_ohm):
    """Positive prescribed DC load currents. Independent runs share a sourcing feeder."""
    cabinet = 48 - SOURCE_OHM * sum(amps)
    rows = []
    for (axis, length), current in zip(lengths.items(), amps, strict=True):
        wire = length * copper_loop_per_m(temp_c)
        interfaces = CONTACT_COUNT * contact_ohm
        rows.append(
            dict(
                axis=axis,
                dc_a=current,
                copper_c=temp_c,
                length_m=length,
                interface_mohm=contact_ohm * 1000,
                cabinet_v=cabinet,
                terminal_v=cabinet - current * (wire + interfaces),
                loop_ohm=wire + interfaces,
                copper_w=wire * current**2,
                interfaces_w=interfaces * current**2,
            )
        )
    return rows


def end_temperature(start_c, ambient_c, current_a, seconds, theta, capacity):
    """Exact solution of C dT/dt = I² R_loop(T) - (T-Ta)/theta, per cable metre."""
    heat20 = current_a**2 * 2 * CORE_OHM_M
    rate = (heat20 * ALPHA - 1 / theta) / capacity
    slope = (
        current_a**2 * copper_loop_per_m(start_c) - (start_c - ambient_c) / theta
    ) / capacity
    return start_c + slope * (math.expm1(rate * seconds) / rate if rate else seconds)


def save_rows(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def run(harness, output, ngspice):
    output.mkdir(exist_ok=True, parents=True)
    lengths = json.loads((harness / "motion.json").read_text())["one_way_allocation_m"]
    terminal_study = STUDY / "terminals"
    layout = json.loads((STUDY.parents[1] / "simulation/13000/layout.json").read_text())
    branches = routes(layout)
    for branch in branches:
        if not math.isclose(branch.one_way_m, lengths[branch.joint], abs_tol=1e-9):
            raise ValueError(f"Allocated length differs for {branch.joint}")
    rows = []
    for temp in (20, 70, 90):
        for contact in (0.001, 0.005, 0.010):
            for case, currents in (
                ("four-rated", [6.7] * 4),
                ("four-peak", [11.3] * 4),
                ("distal-peak", [0, 0, 0, 11.3]),
            ):
                rows.extend(
                    dict(case=case, **r)
                    for r in load_case(lengths, currents, temp, contact)
                )
    save_rows(output / "branch-sensitivity.csv", rows)

    scenarios = []
    for theta in (5, 10, 20):
        for capacity in (10, 35):
            for current in (6.7, 11.3):
                hot = 40
                for cycle in range(60):
                    hot = end_temperature(hot, 40, current, 10, theta, capacity)
                    last_peak = hot
                    hot = end_temperature(hot, 40, 0, 50, theta, capacity)
                scenarios.append(
                    dict(
                        theta_K_m_per_W=theta,
                        capacity_J_per_m_K=capacity,
                        pulse_a=current,
                        peak_after_60_cycles_c=last_peak,
                        cooled_after_60_cycles_c=hot,
                        continuous_60s_c=end_temperature(
                            40, 40, current, 60, theta, capacity
                        ),
                    )
                )
    save_rows(output / "thermal-sensitivity.csv", scenarios)

    replay = {}
    for name in (
        "recovery-lower-shunt",
        "stop-lower-shunt",
        "pulse-low-return",
        "pulse-22u",
    ):
        source = terminal_study / (name + ".cir")
        deck = source.read_text()
        hot = []
        for k, b in enumerate(branches, 1):
            resistance = (
                lengths[b.joint] * copper_loop_per_m(90) + CONTACT_COUNT * 0.005
            )
            deck, count = re.subn(
                rf"(?m)^Rwire{k} link r{k} [^\n]+$",
                f"Rwire{k} link r{k} {resistance:.12g}",
                deck,
            )
            if count != 1:
                raise ValueError(f"Missing branch in {source}")
            hot.append(replace(b, loop_ohm=resistance))
        caps = np.array(
            [
                float(re.search(rf"(?m)^Cinput{k} c{k} 0 (\S+)", deck)[1])
                for k in range(1, 5)
            ]
        )
        (output / (name + ".cir")).write_text(deck)
        w = simulate(deck, ngspice)
        result = analyze(w, hot, caps)
        if result["balance_prefix_error_j"] > 0.002:
            raise ValueError(f"Distributed energy imbalance for {name}")
        currents = w[:, 5::4]
        result.update(
            source_sha256=digest(source),
            rms_branch_a=np.sqrt(
                np.trapezoid(currents**2, w[:, 0], axis=0) / (w[-1, 0] - w[0, 0])
            ).tolist(),
        )
        replay[name] = result
    limits = {
        str(current): (70 - 40) / (current**2 * copper_loop_per_m(70))
        for current in (6.7, 11.3)
    }
    (output / "results.json").write_text(
        json.dumps(
            dict(
                allocation_sha256=digest(harness / "motion.json"),
                max_theta_for_70c_40c_ambient_K_m_per_W=limits,
                hot_circuit_replay=replay,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default="ngspice")
    parser.add_argument("--output", type=Path, default=HARNESS / "electrothermal")
    args = parser.parse_args()
    run(HARNESS, args.output, args.ngspice)
