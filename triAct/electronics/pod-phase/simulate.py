"""Transient margin screen of the independent enable and fault feedback on the phase PCB."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np

HERE = Path(__file__).resolve().parent


def run_case(tool, label, vdd, rscale, rinternal, cap_pf, sink, vthreshold, leak_ua):
    src = (HERE / "preload.cir").read_text()
    params = {
        "vdd": vdd,
        "r17": 150000 * rscale,
        "r18": 330000 * (2 - rscale),
        "rinternal": rinternal,
        "ceff": cap_pf * 1e-12,
        "fault_sink": sink,
        "vto": vthreshold - math.sqrt(0.002 / 0.05),
        "leak": leak_ua * 1e-6,
    }
    for key, val in params.items():
        src = src.replace("@" + key, str(val))
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        (path / "test.cir").write_text(src)
        proc = subprocess.run(
            [tool, "-b", "test.cir"],
            cwd=path,
            capture_output=True,
            text=True,
            check=True,
        )
        if "Error" in proc.stdout or "Error" in proc.stderr:
            raise RuntimeError(proc.stderr + proc.stdout)
        tr = np.loadtxt(path / "trace.txt", skiprows=1)
    tm, pb, en, feedback, sleep, vm = tr.T

    def window(a, b):
        return (tm >= a / 1000) & (tm <= b / 1000)

    def at(t, signal):
        return float(signal[np.searchsorted(tm, t * 0.001)])

    def delay(t, signal, high, level):
        mask = window(t, t + 1) & ((signal >= level) if high else (signal <= level))
        return float((tm[mask][0] - t * 0.001) * 1e6)

    # Probe static levels + transition polarity; 1.8 V and .60 V are design screening levels.
    assert max(en[window(1, 4.8)]) < 0.60 and min(feedback[window(1, 4.8)]) > 0.7 * vdd
    assert max(sleep[window(10, 20)]) < 0.60
    assert min(sleep[window(24, 34)]) > 1.5 and max(en[window(24, 34)]) < 0.60
    assert min(en[window(36, 44)]) > 1.8 and max(feedback[window(36, 44)]) < 0.3 * vdd
    assert max(en[window(46, 51)]) < 0.60 and min(feedback[window(46, 51)]) > 0.7 * vdd
    assert max(en[window(55, 59)]) < 0.60 and min(feedback[window(55, 59)]) > 0.7 * vdd
    assert max(sleep[window(68, 69)]) < 0.60 and min(en[window(68, 69)]) > 1.8
    assert max(en[window(71, 71.9)]) < 0.6 and max(sleep[window(71, 71.9)]) < 0.60
    assert min(en[window(81, 84)]) > 1.8 and max(sleep[window(81, 84)]) < 0.60
    return {
        "case": label,
        "vdd_V": vdd,
        "R17_ohm": params["r17"],
        "R18_ohm": params["r18"],
        "internal_pulldown_ohm": rinternal,
        "assumed_fault_sink_ohm": sink,
        "total_EN_cap_pF": cap_pf,
        "Q3_threshold_at_1mA_V": vthreshold,
        "injected_PB2_leak_uA": leak_ua,
        "high_Z_boot_EN_V": at(4, en),
        "awake_dry_EN_V": at(34, en),
        "awake_dry_nSLEEP_V": at(34, sleep),
        "enabled_EN_V": at(44, en),
        "enabled_PA5_V": at(44, feedback),
        "fault_EN_V": at(50, en),
        "fault_PA5_V": at(50, feedback),
        "rise_to_1p8_us": delay(35, en, True, 1.8),
        "fault_to_0p6_us": delay(45, en, False, 0.60),
        "command_off_to_0p6_us": delay(54, en, False, 0.60),
        "reset_high_Z_to_0p6_us": delay(70, en, False, 0.60),
        "brownout_nSLEEP_V": at(82, sleep),
        "ARM_veto_nSLEEP_V": at(68, sleep),
        "external_R17_Ceff_us": params["r17"] * cap_pf * 1e-6,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ngspice", default="ngspice")
    args = ap.parse_args()
    with (HERE / "bom.csv").open() as f:
        values = {r["Reference"]: r["Value"] for r in csv.DictReader(f)}
    assert [
        values[x]
        for x in ("R17", "R18", "C11", "R19", "R7", "R8", "R9", "R10", "R11", "R12")
    ] == ["150k", "330k", "47pF", "10k", "215k", "10k", "33k", "12k", "100k", "100k"]
    cases = [
        ("nominal", 3.30, 1, 2e6, 100, 16e3, 1.18, 0.07),
        ("low drive, adverse readback", 3.0, 1.01, 1.6e6, 120, 24e3, 1.5, -0.2),
        ("high drive, weak fault sink", 3.6, 0.99, 2.4e6, 120, 24e3, 0.85, 1),
        ("minimum RC", 3.30, 0.99, 2e6, 48, 12e3, 0.85, -0.2),
    ]
    report = {
        "model": "Transient behavioral screening of fitted EN/nFAULT and independent nSLEEP nets",
        "inputs_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                HERE / "preload.cir",
                HERE / "bom.csv",
                HERE / "pod-phase.kicad_pcb",
            )
        },
        "cases": [run_case(args.ngspice, *c) for c in cases],
        "limits": "No semiconductor production limits for the sampled EN trip, internal fault resistance extremes, electrical settling or resulting physical motion. Characterize on the actual board.",
    }
    assert all(r["external_R17_Ceff_us"] < 20 for r in report["cases"])
    (HERE / "review/enable-spice.json").write_text(json.dumps(report, indent=2) + "\n")
    for r in report["cases"]:
        print(
            r["case"],
            "EN drive/fault",
            round(r["enabled_EN_V"], 3),
            round(r["fault_EN_V"], 3),
        )


if __name__ == "__main__":
    main()
