"""Distributed four-drive DC link on the recorded CHD microscope arm layout."""

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.integrate import cumulative_trapezoid, solve_ivp

from kit import ELBOW_MM, JOINT_MM, LINK_MM

STUDY = Path(__file__).resolve().parent / "generated/post-mount/chd-20/metrology/dc-bus"
CAB_CAP = 0.0022
ESR = 0.04
LABELS = ["cabinet", "J1", "J2", "J3", "J4"]
COLUMNS = ["time_s", "cabinet_v", "source_a", "dump_a"] + [
    f"j{k}_{kind}" for k in range(1, 5) for kind in ("v", "wire_a", "drive_a", "cap_v")
]
# SPICE writes the transient time as the first column.
SIGNALS = ["v(link)", "i(vfeed)", "i(vdump)"] + [
    value
    for k in range(1, 5)
    for value in (f"v(d{k})", f"i(Lwire{k})", f"i(Vs{k})", f"v(c{k})")
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class Branch:
    joint: str
    module_index: int
    centerline_to_joint_m: float
    service_and_fixed_m: float
    one_way_m: float
    loop_ohm: float
    loop_h: float


def routes(layout):
    travel = 0.0
    branches = []
    spans = {"elbow": math.pi / 2 * ELBOW_MM, "link": LINK_MM, "joint": JOINT_MM}
    for index, (kind, _) in enumerate(layout["modules"]):
        if kind == "joint":
            axis = len(branches) + 1
            # Z132 stator datum is a surrogate for the unpublished connector location.
            center = (travel + 132) / 1000
            allowance = 0.50 + 0.10 * axis
            length = center + allowance
            branches.append(
                Branch(
                    f"J{axis}",
                    index,
                    center,
                    allowance,
                    length,
                    0.02 + 0.050 * length,
                    0.8e-6 * length,
                )
            )
        travel += spans[kind]
    if len(branches) != 4:
        raise ValueError("The enrolled microscope capture has four drive channels")
    return branches


def network(k, b, initial, cap, l_scale):
    return "\n".join(
        [
            f"Rwire{k} link r{k} {b.loop_ohm:.12g}",
            f"Lwire{k} r{k} d{k} {b.loop_h*l_scale:.12g} IC=0",
            f"Resr{k} d{k} c{k} {ESR}",
            f"Cinput{k} c{k} 0 {cap:.12g} IC={initial}",
            f"Vs{k} d{k} load{k} 0",
        ]
    )


def motion_deck(original, branches, initial, cap):
    # Keep the archived source, dump, power inputs, bin edges and solver settings.
    for k, branch in enumerate(branches, 1):
        old = f"Vs{k} link d{k} 0\nBdrive{k} d{k} 0"
        if original.count(old) != 1:
            raise ValueError(f"Missing canonical input for J{k}")
        original = original.replace(
            old, network(k, branch, initial, cap[k - 1], 1) + f"\nBdrive{k} load{k} 0"
        )
    return re.sub(
        r"wrdata measurements.dat [^\n]+",
        "wrdata measurements.dat " + " ".join(SIGNALS),
        original,
    )


def lower_thresholds(base, initial, original_initial):
    voltage = f"Clink link 0 2200u IC={original_initial}"
    switch = "Vt=51.5 Vh=0.5"
    if base.count(voltage) != 1 or base.count(switch) != 1:
        raise ValueError("Shared bus parameters do not match the source circuit")
    return base.replace(voltage, f"Clink link 0 2200u IC={initial}").replace(
        switch, "Vt=50.1 Vh=0.5"
    )


def pulse_points(edge, amps):
    start = 50e-6
    end = start + edge + 100e-6
    return np.array([0, start, start + edge, end, end + edge, 600e-6]), np.array(
        [0, 0, -amps, -amps, 0, 0]
    )


def pulse_deck(base, branches, caps, edge, amps, l_scale, step, initial=51.9):
    start = base.index("Vp1 ")
    lines = [base[:start].strip()]
    times, currents = pulse_points(edge, amps)
    for k, branch in enumerate(branches, 1):
        lines.append(network(k, branch, initial, caps[k - 1], l_scale))
        points = " ".join(f"{t:.12g} {i:.12g}" for t, i in zip(times, currents))
        stimulus = f"PWL({points})" if k == 4 else "0"
        lines.append(f"Idrive{k} load{k} 0 {stimulus}")
    lines += [
        ".options reltol=1e-7 abstol=1e-11 method=gear",
        ".control",
        "set wr_singlescale",
        f"tran {step:.12g} 0.0006 0 {step:.12g} uic",
        "set numdgt=15",
        "wrdata measurements.dat " + " ".join(SIGNALS),
        "quit",
        ".endc",
        ".end",
    ]
    return "\n".join(lines) + "\n"


def simulate(deck, executable):
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        path = directory / "network.cir"
        path.write_text(deck)
        p = subprocess.run(
            [executable, "-b", str(path)], cwd=directory, capture_output=True, text=True
        )
        output = directory / "measurements.dat"
        if (
            p.returncode
            or not output.exists()
            or "simulation(s) aborted" in (p.stdout + p.stderr).lower()
        ):
            raise RuntimeError((p.stdout + p.stderr)[-3000:])
        w = np.loadtxt(output)
    duration = float(re.search(r"(?m)^tran \S+ (\S+)", deck)[1])
    if not (
        np.isfinite(w).all()
        and w.shape[1] == len(COLUMNS)
        and np.all(np.diff(w[:, 0]) > 0)
        and abs(w[-1, 0] - duration) < 1e-10
    ):
        raise ValueError("Incomplete transient")
    return w


def analyze(w, branches, caps, l_scale=1):
    t, v, source, dump = w[:, :4].T
    terminal, wire, load, internal = (w[:, start::4] for start in range(4, 8))
    r = np.array([b.loop_ohm for b in branches])
    l = np.array([b.loop_h * l_scale for b in branches])
    stored = (CAB_CAP * v**2 + (l * wire**2 + caps * internal**2).sum(axis=1)) / 2
    losses = (r * wire**2 + ESR * (wire - load) ** 2).sum(axis=1)
    power = v * (source - dump) - (terminal * load).sum(axis=1) - losses
    balance = cumulative_trapezoid(power, t, initial=0) - (stored - stored[0])
    voltages = np.column_stack([v, terminal])
    return dict(
        peak_v=voltages.max(axis=0).tolist(),
        min_v=voltages.min(axis=0).tolist(),
        time_of_peak_s=t[voltages.argmax(axis=0)].tolist(),
        max_terminal_minus_cabinet_v=(terminal - v[:, None]).max(axis=0).tolist(),
        drive_work_j=np.trapezoid(terminal * load, t, axis=0).tolist(),
        dump_energy_j=float(np.trapezoid(v * dump, t)),
        harness_esr_loss_j=float(np.trapezoid(losses, t)),
        balance_prefix_error_j=float(abs(balance).max()),
        peak_dump_a=float(dump.max()),
        duration_s=float(t[-1]),
        samples=len(t),
    )


def pulse_witness(w, branches, caps, edge, amps, l_scale):
    """Independent lumped state equations on a no-switch diagnostic interval."""
    times, currents = pulse_points(edge, amps)
    l = np.array([b.loop_h * l_scale for b in branches])
    r = np.array([b.loop_ohm for b in branches])

    def rhs(t, state):
        bus, wire, internal = state[0], state[1:5], state[5:9]
        draw = np.array([0, 0, 0, np.interp(t, times, currents)])
        terminal = internal + ESR * (wire - draw)
        return np.r_[
            (-bus / (1e10 + 220) - sum(wire)) / CAB_CAP,
            (bus - r * wire - terminal) / l,
            (wire - draw) / caps,
        ]

    solved = solve_ivp(
        rhs,
        (0, max(w[-1, 0], times[-1])),
        np.r_[51.9, np.zeros(4), np.full(4, 51.9)],
        rtol=2e-9,
        atol=1e-11,
        max_step=edge / 4,
        t_eval=w[:, 0],
    )
    if not solved.success or min(solved.y[0]) <= 48 or max(solved.y[0]) >= 52:
        raise ValueError("Pulse witness requires an inactive cabinet switch and source")
    draw = np.interp(w[:, 0], times, currents)
    far = solved.y[8] + ESR * (solved.y[4] - draw)
    return dict(
        max_cabinet_error_v=float(abs(solved.y[0] - w[:, 1]).max()),
        max_j4_error_v=float(abs(far - w[:, 16]).max()),
    )


def save_voltages(path, w):
    np.savetxt(
        path,
        w[:, [0, 1, 4, 8, 12, 16]],
        fmt="%.12g",
        delimiter=",",
        header="time_s,cabinet_v,j1_v,j2_v,j3_v,j4_v",
        comments="",
    )


def run(study, output, executable):
    circuit = study / "circuit"
    comparison = json.loads((circuit / "comparison.json").read_text())
    layout = study.parents[1] / "simulation/13000/layout.json"
    branches = routes(json.loads(layout.read_text()))
    output.mkdir(parents=True, exist_ok=True)
    report = dict(
        layout_sha256=digest(layout),
        branch_parameters=[asdict(b) for b in branches],
        voltage_order=LABELS,
        cases={},
    )
    base = (circuit / "stop-shunt.cir").read_text()
    caps = np.full(4, 22e-6)
    motion_waves = {}
    braking_waves = {}
    for name, original in [("recovery", "shunt"), ("stop", "stop-shunt")]:
        parent = comparison["cases"][original]
        path = circuit / (original + ".cir")
        if digest(path) != parent["netlist_sha256"]:
            raise ValueError(f"Changed input {path}")
        deck = motion_deck(path.read_text(), branches, parent["initial_v"], caps)
        (output / (name + ".cir")).write_text(deck)
        w = simulate(deck, executable)
        result = analyze(w, branches, caps)
        np.testing.assert_allclose(
            result["drive_work_j"],
            parent["measured"]["drive_signed_input_j"],
            atol=0.0002,
            rtol=0,
        )
        if result["balance_prefix_error_j"] > 0.002:
            raise ValueError(f"Distributed energy balance failed for {name}")
        result["parent_netlist_sha256"] = digest(path)
        report["cases"][name] = result
        motion_waves[name] = w[:, [0, 1, 4, 8, 12, 16]]
        revised_initial = 50.5 if original == "stop-shunt" else 48.0
        revised = motion_deck(
            lower_thresholds(path.read_text(), revised_initial, parent["initial_v"]),
            branches,
            revised_initial,
            caps,
        )
        wave = simulate(revised, executable)
        tuned = analyze(wave, branches, caps)
        tuned["initial_v"] = revised_initial
        report["cases"][name + "-lower-shunt"] = tuned
        (output / (name + "-lower-shunt.cir")).write_text(revised)
        if name == "stop":
            # Apply the hypothetical current edge during actual recorded braking.
            # Preserve the complete lead-in from t=0 through the first excursion.
            for label, source, record in [
                ("original", deck, w),
                ("lower", revised, wave),
            ]:
                trigger = float(record[np.flatnonzero(record[:, 3] > 0.1)[0], 0])
                pulse = f"Iedge load4 0 PWL(0 0 {trigger:.12g} 0 {trigger+2e-6:.12g} -2 {trigger+102e-6:.12g} -2 {trigger+104e-6:.12g} 0)"
                combined = source.replace(".options", pulse + "\n.options")
                combined = re.sub(
                    r"(?m)^tran [^\n]+",
                    f"tran 2e-7 {trigger+600e-6:.12g} 0 2e-7 uic",
                    combined,
                )
                # The voltage probe for branch work must also sense the injected return.
                evidence = simulate(combined, executable)
                details = analyze(evidence, branches, caps)
                selected = evidence[:, 0] >= trigger - 50e-6
                braking_waves[label] = (trigger, evidence[selected][:, [0, 1, 16]])
                details["pulse_start_s"] = trigger
                details["original_power_input_sha256"] = digest(path)
                report["cases"]["braking-pulse-" + label] = details
                (output / ("braking-pulse-" + label + ".cir")).write_text(combined)
    control = pulse_deck(base, branches, caps, 2e-6, 0.25, 1, 2e-7)
    (output / "pulse-low-return.cir").write_text(control)
    w = simulate(control, executable)
    report["cases"]["pulse-low-return"] = analyze(w, branches, caps)
    save_voltages(output / "pulse-low-return.csv", w)
    rows = []
    plot_cases = {}
    precharged = lower_thresholds(base, 50.6, 51.9)
    for remote_uf in [10, 22, 100, 220]:
        for ls in [0.5, 1, 2]:
            for edge_us in [2, 20]:
                local = caps.copy()
                local[-1] = remote_uf * 1e-6
                deck = pulse_deck(base, branches, local, edge_us * 1e-6, 2.0, ls, 2e-7)
                w = simulate(deck, executable)
                stats = analyze(w, branches, local, ls)
                row = dict(
                    j4_cap_uf=remote_uf,
                    inductance_factor=ls,
                    edge_us=edge_us,
                    peak_cabinet_v=stats["peak_v"][0],
                    peak_j4_v=stats["peak_v"][4],
                    max_balance_error_j=stats["balance_prefix_error_j"],
                )
                revision = pulse_deck(
                    precharged,
                    branches,
                    local,
                    edge_us * 1e-6,
                    2.0,
                    ls,
                    2e-7,
                    initial=50.6,
                )
                revised = analyze(simulate(revision, executable), branches, local, ls)
                row.update(
                    lower_initial_peak_cabinet_v=revised["peak_v"][0],
                    lower_initial_peak_j4_v=revised["peak_v"][4],
                    lower_initial_worst_point_v=max(revised["peak_v"]),
                    lower_initial_energy_error_j=revised["balance_prefix_error_j"],
                )
                rows.append(row)
                if remote_uf in (22, 220) and ls == 1 and edge_us == 2:
                    name = f"pulse-{remote_uf}u"
                    (output / (name + ".cir")).write_text(deck)
                    fine = simulate(
                        pulse_deck(base, branches, local, 2e-6, 2, ls, 1e-7), executable
                    )
                    stats["half_step_peak_change_v"] = abs(
                        float(fine[:, 16].max()) - stats["peak_v"][4]
                    )
                    stats["ode_witness"] = pulse_witness(
                        w, branches, local, 2e-6, 2, ls
                    )
                    report["cases"][name] = stats
                    plot_cases[name] = w[:, [0, 1, 16]]
                    save_voltages(output / (name + ".csv"), w)
    with (output / "sensitivity.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "results.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    plot(motion_waves, plot_cases, braking_waves, output)


def plot(motion, pulses, braking, output):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 2, figsize=(11, 9), layout="constrained")
    for ax, (name, values) in zip(axes[0], motion.items()):
        for k, label in enumerate(LABELS):
            ax.plot(values[:, 0], values[:, k + 1], lw=1, label=label)
        ax.set(
            title=f"Recorded {name} power inputs",
            xlabel="Time (s)",
            ylabel="Voltage (V)",
        )
    axes[0, 0].legend(ncol=3, fontsize=8)
    for ax, (name, wave) in zip(axes[1], pulses.items()):
        ax.plot(wave[:, 0] * 1e6, wave[:, 1], label="Cabinet")
        ax.plot(wave[:, 0] * 1e6, wave[:, 2], label="J4")
        ax.axhline(52.1, ls=":", color="black", label="Illustrative review limit")
        ax.set(
            title=f"2 A return pulse, J4 capacitance {name.split('-')[1][:-1]} µF",
            xlabel="Time (µs)",
            ylabel="Voltage (V)",
        )
    axes[1, 0].legend(fontsize=8)
    for ax, (label, (trigger, wave)) in zip(axes[2], braking.items()):
        ax.plot((wave[:, 0] - trigger) * 1e6, wave[:, 1], label="Cabinet")
        ax.plot((wave[:, 0] - trigger) * 1e6, wave[:, 2], label="J4")
        ax.axhline(52.1, ls=":", color="black")
        ax.set(
            title=f"2 A pulse during powered stop, {label} thresholds",
            xlabel="Time from imposed pulse (µs)",
            ylabel="Voltage (V)",
        )
    for ax in axes.flat:
        ax.grid(alpha=0.2)
    fig.savefig(output / "terminal-voltages.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--study", type=Path, default=STUDY)
    p.add_argument("--output", type=Path, default=STUDY / "terminals")
    p.add_argument("--ngspice", default="ngspice")
    a = p.parse_args()
    run(a.study, a.output, a.ngspice)
