"""Drive the actual objective endpoint schedule with the routed four-wire branches in ngspice."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import importlib.util
import json
from math import ceil, log, pi
from pathlib import Path
import sys
import tempfile

import layout

HERE = Path(__file__).resolve().parent
CIRCUIT = HERE.parents[1] / "electronics/objective-reader"
spec = importlib.util.spec_from_file_location("or1_signal", CIRCUIT / "signal_check.py")
or1 = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = or1
spec.loader.exec_module(or1)
lengths = {}
for channel in range(5):
    maxlen = (
        max(layout.length(layout.wire(channel, pin)) for pin in range(4)) + 1.75 + 10
    )
    lengths[channel] = ceil(maxlen / 5) * 0.005
# An intentionally surrounding return conductor at the assumed outer surface gives
# a conservative 2-D electrostatic screen. Verify GND and cross-channel C on the loom.
coax = 2 * pi * 8.8541878128e-12 * 4 / log(0.75 / 0.31) * 1e12
assert coax < 300
caps = {i: ceil(300 * m + 30) for i, m in lengths.items()}
original = or1.deck


def with_coupling(case, schedule):
    result = original(case, schedule)
    if case.name.startswith("bare-"):
        return result
    extra = []
    for i in range(5):
        # One extra full channel-capacitance from the adjacent driven LED
        # cathode. Xfork*.drain switches even on electrically dark channels.
        extra.append(f"Ccouple{i} xfork{i}.line xfork{(i + 1) % 5}.drain {caps[i]}p")
    return result.replace(
        ".options method=gear", "\n".join(extra) + "\n.options method=gear"
    )


or1.deck = with_coupling


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ngspice", default="ngspice")
    args = ap.parse_args()
    cases = [or1.Trial("bare-reference", cable_pf=0)]
    for trial in or1.trials():
        # Keep original faults and adverse charge, supply and recovery; per-lead
        # loading and contact resistance are applied to every channel.
        changed = {
            i: {
                "cwire": f"{max(caps[i], trial.cable_pf if trial.cable_pf > 100 else 0)}p",
                "wire": max(1.5, trial.wire_ohm),
                **trial.changed.get(i, {}),
            }
            for i in range(5)
        }
        cases.append(replace(trial, changed=changed))
    schedule = or1.firmware_schedule()
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(4) as pool:
        rows = list(
            pool.map(
                lambda q: or1.simulate(q, args.ngspice, Path(scratch), schedule), cases
            )
        )
    byname = {r["trial"]["name"]: r for r in rows}
    ref = byname["bare-reference"]["raw"]
    nominal = byname["word-01011"]["raw"]
    assert rows[0]["decoded"] == byname["word-01011"]["decoded"] == "10x"
    paths = [
        CIRCUIT / "fork.cir",
        CIRCUIT / "signal_check.py",
        or1.ENDPOINT / "main.py",
        or1.ENDPOINT / "proof.py",
    ]
    data = dict(
        model_sources={
            str(p.relative_to(HERE.parents[1])): sha256(p.read_bytes()).hexdigest()
            for p in paths
        },
        max_paid_wire_cut_m=lengths,
        coax_screen_pF_per_m=coax,
        planning_capacitance_pF_per_m=300,
        extra_discrete_pF=30,
        loaded_capacitance_pF=caps,
        independently_added_aggressor_capacitances_pF=caps,
        series_resistance_per_wire_tested_ohms=[1.5, 2.0],
        bare_C_comparison_max_delta_counts=max(
            abs(a - b) for rr, ss in zip(ref, nominal) for a, b in zip(rr, ss)
        ),
        tests=len(rows),
        retained_adc_conversions=len(rows) * 42,
        nominal_raw=nominal,
        trials=[
            dict(name=r["trial"]["name"], decoded=r["decoded"], reason=r["reason"])
            for r in rows
        ],
        qualification="Idealized cable screen with existing optical behavioral parameters. Actual conductor resistance, interwire capacitance, ambient response and powered motor interference require measurement.",
    )
    (HERE / "review/electrical.json").write_text(json.dumps(data, indent=2) + "\n")
    print(
        "Simulated",
        len(rows),
        "complete independent-strobe acquisitions. Loaded capacitances pF:",
        caps,
    )


if __name__ == "__main__":
    main()
