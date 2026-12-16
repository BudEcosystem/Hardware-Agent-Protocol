"""Exercise the saved KiCad reader netlist and bound the four contact-code windows."""

import argparse
import csv
import itertools
import json
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

BASE = Path(__file__).resolve().parent
OUTPUTS = ("SEATED", "CLEAR", "RETRACTED", "AWAY")
# TI TLV1704, PW package. Each tuple is the noninverting input, inverting input, output.
COMPARATORS = ((5, 4, 2), (7, 6, 1), (9, 8, 14), (11, 10, 13))
LADDER = (44200, 8060, 4020, 8060, 4530, 6490, 1500, 6040, 17400)
TOL = 0.015
SUPPLIES = (11.4, 12.0, 12.6)
# Comparator offset, bounded total input bias and differential pickup at the input.
ERROR_V = 0.0055 + 0.005 + 0.060


def parallel(a, b):
    return a * b / (a + b)


def margin_report():
    # Monotone extrema. Allow up to 10 ohms of total series wiring/contact resistance
    # and a 1 megohm parallel leak on each field loop. All values in ohms.
    pin = parallel(6800, 2200)
    values = {
        "SEATED": (pin, 0),
        "CLEAR": (6800, 6),
        "RETRACTED": (2700, 2),
        "AWAY": (4700, 4),
    }
    report = {}
    for name, (load, index) in values.items():
        lo = parallel(load * (1 - TOL), 1e6)
        hi = load * (1 + TOL) + 10
        vlo = lo / (lo + 1800 * (1 + TOL))
        vhi = hi / (hi + 1800 * (1 - TOL))
        low_leg = sum(LADDER[: index + 1]) * (1 + TOL)
        high_leg = sum(LADDER[index + 1 :]) * (1 - TOL)
        highest_lower_limit = low_leg / (low_leg + high_leg)
        low_leg = sum(LADDER[: index + 2]) * (1 - TOL)
        high_leg = sum(LADDER[index + 2 :]) * (1 + TOL)
        lowest_upper_limit = low_leg / (low_leg + high_leg)
        margin = (
            min(vlo - highest_lower_limit, lowest_upper_limit - vhi) * min(SUPPLIES)
            - ERROR_V
        )
        assert margin > 0, (name, margin)
        report[name] = {
            "nominal_ohms": round(load, 3),
            "input_fraction": [vlo, vhi],
            "remaining_margin_V": round(margin, 4),
        }
    return report


def spice_subcircuit(xml):
    tree = ET.parse(xml)
    nets = {
        (p.get("ref"), p.get("pin")): n.get("name").lstrip("/")
        for n in tree.findall(".//nets/net")
        for p in n.findall("node")
    }
    with (BASE / "connections.csv").open() as f:
        expected = {(r["Reference"], r["Pin"]): r["Net"] for r in csv.DictReader(f)}
    assert expected == nets
    spice = [".subckt reader V12 RET PIN TAIL " + " ".join(OUTPUTS)]
    for comp in tree.findall(".//components/comp"):
        ref = comp.get("ref")

        def node(pin):
            return nets[ref, str(pin)]

        if ref[0] in "RC":
            spice.append(f"{ref} {node(1)} {node(2)} {comp.findtext('value')}")
        elif ref[0] == "U":
            assert (node(3), node(12)) == ("V12", "RET")
            for plus, minus, out in COMPARATORS:
                spice.append(
                    f"S{ref}_{out} {node(out)} RET {node(minus)} {node(plus)} OC"
                )
    spice.extend([".ends", ".model OC sw(ron=220 roff=1e10 vt=0 vh=0.0001)"])
    return spice


def run_case_set(work, binary, subckt, supply):
    # Values include a cable short/open and removal of the stationary 6k8 while seated.
    # The fitted receiver can also be imitated by an exact matching resistance.
    pin_codes = (
        ("seated", parallel(2200, 6800), 0),
        ("clear", 6800, 1),
        ("open", 1e12, None),
        ("short", 0.1, None),
        ("eol missing seated", 2200, None),
        ("swapped back", 2700, None),
        ("swapped away", 4700, None),
    )
    tail_codes = (
        ("retracted", 2700, 2),
        ("away", 4700, 3),
        ("open", 1e12, None),
        ("short", 0.1, None),
        ("both throws", parallel(2700, 4700), None),
        ("swapped seated", parallel(2200, 6800), None),
        ("swapped clear", 6800, None),
    )
    deck = [
        "KiCad dock reader circuit with behavioral comparator outputs",
        *subckt,
        f"Vmain s 0 {supply}",
    ]
    expected = []
    outputs = []
    cases = itertools.product(pin_codes, tail_codes)
    for i, ((pname, pr, pi), (tname, tr, ti)) in enumerate(cases):
        pins = [f"n{i}_{j}" for j in range(4)]
        deck.extend(
            [
                f"X{i} s 0 p{i} t{i} {' '.join(pins)} reader",
                f"Rp{i} p{i} 0 {pr}",
                f"Rt{i} t{i} 0 {tr}",
            ]
        )
        for j, pin in enumerate(pins):
            deck.append(f"Rload_{i}_{j} {pin} 0 1meg")
        outputs.extend(f"v({pin})" for pin in pins)
        expected.append((pname, tname, pi, ti))
    deck.extend(
        [
            ".control",
            "set wr_singlescale",
            "op",
            "wrdata samples " + " ".join(outputs),
            "quit",
            ".endc",
            ".end",
        ]
    )
    (work / "sim.cir").write_text("\n".join(deck) + "\n")
    subprocess.run([binary, "-b", "sim.cir"], cwd=work, capture_output=True, check=True)
    samples = [float(v) for v in (work / "samples").read_text().split()][1:]
    assert len(samples) == 4 * len(expected)
    low, high = [], []
    for i, (pname, tname, pi, ti) in enumerate(expected):
        for j, measured in enumerate(samples[4 * i : 4 * i + 4]):
            wanted = j in (pi, ti)
            valid = measured > 0.8 * supply if wanted else measured < 0.2 * supply
            assert valid, (pname, tname, j, measured)
            (high if wanted else low).append(measured)
    return {
        "supply_V": supply,
        "field_pairs": len(expected),
        "highest_low_V": max(low),
        "lowest_high_V": min(high),
    }


def crossing_report(work, binary, subckt):
    # A slow conductor break can pass through the valid 6.8k window. The model
    # begins seated with the tail away, then increases the field resistance to 1 megohm.
    nodes = " ".join(OUTPUTS)
    deck = [
        "Contact loss while tail is away",
        *subckt,
        "Vmain s 0 12",
        "Vclock k 0 PWL(0 0 1m 0 2m 1 5m 1)",
        f"X1 s 0 p t {nodes} reader",
        "Rt t 0 4700",
        "Cp p 0 4.7n",
        "Ct t 0 4.7n",
        "Bfield p 0 I=V(p)/(1662.222*exp(6.4*V(k)))",
        ".control",
        "set wr_singlescale",
        "tran 0.5u 5m",
        "wrdata crossing v(SEATED) v(CLEAR) v(RETRACTED) v(AWAY)",
        "quit",
        ".endc",
        ".end",
    ]
    (work / "cross.cir").write_text("\n".join(deck) + "\n")
    subprocess.run(
        [binary, "-b", "cross.cir"], cwd=work, capture_output=True, check=True
    )
    rows = [
        list(map(float, line.split()))
        for line in (work / "crossing").read_text().splitlines()
    ]
    pulse = [t for t, _, clear, _, _ in rows if clear > 9.6]
    assert rows[0][1] > 9.6 and len(pulse) > 2 and rows[-1][2] < 2.4
    assert all(tail < 2.4 and away > 9.6 for _, _, _, tail, away in rows)
    return {
        "modeled_ramp_ms": 1.0,
        "line_C_nF": 4.7,
        "spurious_clear_high_us": round((max(pulse) - min(pulse)) * 1e6, 2),
        "settled_fault_pin_outputs": [False, False],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default="ngspice")
    parser.add_argument("--kicad-cli", default="kicad-cli")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        xml = work / "source.xml"
        subprocess.run(
            [
                args.kicad_cli,
                "sch",
                "export",
                "netlist",
                "--format",
                "kicadxml",
                "-o",
                str(xml),
                str(BASE / "dock-reader.kicad_sch"),
            ],
            capture_output=True,
            check=True,
        )
        subckt = spice_subcircuit(xml)
        cases = [
            run_case_set(work, args.ngspice, subckt, supply) for supply in SUPPLIES
        ]
        crossing = crossing_report(work, args.ngspice, subckt)
    result = {
        "slow_open_ngspice": crossing,
        "steady_state_ngspice": cases,
        "endpoint_corner_bounds": margin_report(),
        "comparator": "behavioral open collector",
        "stimulus": "independent equivalent field resistances and regulated bench supply",
    }
    text = json.dumps(result, indent=2)
    if args.save:
        (BASE / "review/contacts.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
