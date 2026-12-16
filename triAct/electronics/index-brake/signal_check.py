"""Solve the released two-channel readout and check the static and transient acceptance conditions."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import numpy as np

BASE = Path(__file__).resolve().parent


def run(exe):
    net = (BASE / "response.cir").read_text()
    levels = [1.0, 3.0, 5.0, 7.0, 9.0]
    cases = {
        "normal": ([], [(1, 0), (0, 0), (0, 1), (0, 0), (1, 0)]),
        "lock_emitter_or_detector_open": (
            [("90u 2m 90u", "0 2m 0"), ("8.01m 90u", "8.01m 0")],
            [(0, 0), (0, 0), (0, 1), (0, 0), (0, 0)],
        ),
        "plug_signals_open": ([("RLO=1k RFR=1k", "RLO=1e12 RFR=1e12")], [(0, 0)] * 5),
        "both_windows_transmitting": (
            [
                (
                    "VLOCK lock_ph 0 PWL(0 90u 2m 90u 2.01m 0 8m 0 8.01m 90u)",
                    "VLOCK lock_ph 0 90u",
                ),
                (
                    "VFREE free_ph 0 PWL(0 0 4m 0 4.01m 90u 6m 90u 6.01m 0)",
                    "VFREE free_ph 0 90u",
                ),
            ],
            [(1, 1)] * 5,
        ),
        "weak_free_light": (
            [("4.01m 90u 6m 90u", "4.01m 10u 6m 10u")],
            [(1, 0), (0, 0), (0, 0), (0, 0), (1, 0)],
        ),
        "low_supply_high_capacitance": (
            [("SUP=3.30 CINPUT=100p CCABLE=1n", "SUP=3.0 CINPUT=470p CCABLE=2n")],
            [(1, 0), (0, 0), (0, 1), (0, 0), (1, 0)],
        ),
        "lock_collector_short": (
            [("Xlock v3", "Rfault lock_c 0 .1\nXlock v3")],
            [(1, 0), (1, 0), (1, 1), (1, 0), (1, 0)],
        ),
    }
    rows = {}
    for name, (subs, expected) in cases.items():
        s = net
        for a, b in subs:
            assert a in s
            s = s.replace(a, b)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "test.cir").write_text(s)
            subprocess.run(
                [exe, "-b", "test.cir"],
                cwd=d,
                check=True,
                capture_output=True,
                text=True,
            )
            wave = np.loadtxt(d / "results.txt", skiprows=1)
        supply = 3.0 if name == "low_supply_high_capacitance" else 3.3
        samples = []
        for ms, exp in zip(levels, expected):
            _, lc, fc, lo, fo = wave[np.abs(wave[:, 0] - ms / 1000).argmin()]
            for val, logical in zip((lo, fo), exp):
                assert val >= supply * 0.7 if logical else val <= supply * 0.3, (
                    name,
                    ms,
                    val,
                    logical,
                )
            samples.append(
                dict(t_ms=ms, collector_v=[lc, fc], loader_v=[lo, fo], bits=list(exp))
            )
        rows[name] = samples
    # Conservative go/no-go levels chosen for physical commissioning, not interpolated threshold maxima.
    # Assume the 3.0..3.45 V input range, 1% pull-up, +/-5 uA inverter bias, and +/-0.20V coupled node disturbance.
    min_lit_uA = (3.45 - 0.4) / (68000 * 0.99) * 1e6 + 5
    max_dark_uA = (3.0 - 2.4) / (68000 * 1.01) * 1e6 - 5
    data = dict(
        ngspice=subprocess.check_output([exe, "--version"], text=True)
        .split("ngspice-")[1]
        .split()[0],
        circuit_sha256=hashlib.sha256(net.encode()).hexdigest(),
        rail_challenge_v=[3.0, 3.45],
        normal_nominal_current_mA_per_emitter=(3.3 - 1.1) / 330 * 1000,
        shorted_one_LED_max_mA=3.45 / (330 * 0.99) * 1000,
        minimum_clear_collector_sink_uA_at_0p4V=min_lit_uA,
        maximum_blocked_total_external_sink_uA_at_2p4V=max_dark_uA,
        nominal_model_thresholds_v=[1.0, 1.9],
        measurements=rows,
    )
    (BASE / "review/signal.json").write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps({k: v for k, v in data.items() if k != "measurements"}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ngspice", default="ngspice")
    run(p.parse_args().ngspice)
