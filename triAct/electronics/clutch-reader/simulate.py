"""Run ngspice on the five-wire pickup and grade the samples with the released C decoder."""

import argparse
from collections import Counter
import ctypes
from hashlib import sha256
from itertools import combinations, product
import json
from pathlib import Path
import re
import subprocess
from string import Template
import tempfile

HERE = Path(__file__).resolve().parent
FIRMWARE = HERE.parents[1] / "firmware"
CABLE = [("me", "he"), ("se", "hse"), ("0", "ref"), ("sr", "hsr"), ("mr", "hr")]
END_STATES = {"engaged": (1, 0), "released": (0, 1), "occluded": (0, 0), "flag_absent": (1, 1)}
NOMINAL = dict(
    supply=3.3, series=240.0, pull=100000.0, driver=35.0, ctr=0.02, tau=0.000055, cap=1e-10, dark=0.0000001
)
MODE_NAMES = ["engaged", "released", "transition", "invalid"]
C_WRAPPER = """
#include "clutch.h"
int decode(int a, int b, int c) {
    clutch_scan scan = {.result=POD_CL_INVALID};
    clutch_sample(&scan, 1, a);
    clutch_sample(&scan, 1, b);
    switch (clutch_sample(&scan, 1, c)) {
        case POD_CL_ENGAGED: return 0;
        case POD_CL_RELEASED: return 1;
        case POD_CL_TRANSITION: return 2;
        default: return 3;
    }
}
"""


def native_decoder(temp):
    source = temp / "decode.c"
    binary = temp / "decode.so"
    source.write_text(C_WRAPPER)
    subprocess.run(["cc", "-std=c11", "-shared", "-fPIC", "-I", FIRMWARE, source, "-o", binary], check=True)
    return ctypes.CDLL(str(binary)).decode


def wiring(open_pins=(), swap=()):
    instrument = [nodes[0] for nodes in CABLE]
    for a, b in swap:
        instrument[a - 1], instrument[b - 1] = instrument[b - 1], instrument[a - 1]
    return "\n".join(
        f"Rwire{i} {instrument[i - 1]} {head} {1e10 if i in open_pins else 0.25}"
        for i, (_, head) in enumerate(CABLE, 1)
    )


def simulated_case(
    ngspice,
    temp,
    decode,
    name,
    position,
    *,
    opens=(),
    bridge=(),
    swap=(),
    extras="",
    settings=None,
    stuck=None,
):
    params = dict(NOMINAL, **(settings or {}))
    supply = params["supply"]
    transmit_e, transmit_r = END_STATES[position]
    if bridge:
        a, b = bridge
        extras += f"\nRfault {CABLE[a - 1][1]} {CABLE[b - 1][1]} .15"
    # A timing window covers 0.70–1.00 ms after each strobe, including the
    # shortest interval accepted by the STM32 clock check. Recheck after wrap.
    times = [3.699e-3, 3.996e-3, 4.699e-3, 4.996e-3, 5.699e-3, 5.996e-3]
    measures = [f".meas tran s{i}{n} FIND v({n}) AT={t}" for i, t in enumerate(times) for n in ("se", "sr")]
    measures += [".meas tran ieng FIND i(VmeterE) AT=4.95m", ".meas tran irel FIND i(VmeterR) AT=5.95m"]
    template = (HERE / "pickup.cir").read_text()
    net = Template(template).substitute(**params, transmit_e=transmit_e, transmit_r=transmit_r)
    net = net.replace("WIRING", wiring(opens, swap)).replace("SPLICE", extras)
    if stuck:
        source, level = stuck
        net = re.sub(
            rf"^{source} (\w+) 0 pulse.*$",
            rf"{source} \1 0 {level * supply}",
            net,
            flags=re.MULTILINE | re.IGNORECASE,
        )
    net = net.replace("MEASURES", "\n".join(measures))
    path = temp / "run.cir"
    path.write_text(net)
    run = subprocess.run([ngspice, "-b", path], text=True, capture_output=True, check=True)
    result = {
        n: float(v) for n, v in re.findall(r"^([a-z0-9]+)\s*=\s*([-\d.eE+]+)", run.stdout, re.MULTILINE)
    }
    raw = [[result[f"s{i}se"], result[f"s{i}sr"]] for i in range(len(times))]
    possible = set()
    verdicts = []
    for offsets in product((0, 1), repeat=3):
        slots = []
        uncertain = False
        for slot, offset in enumerate(offsets):
            pair = raw[slot * 2 + offset]
            levels = [([1] if v <= 0.30 * supply else [0] if v >= 0.70 * supply else [0, 1]) for v in pair]
            uncertain |= any(len(bits) > 1 for bits in levels)
            slots.append([a | (b << 1) for a, b in product(*levels)])
        feasible = {MODE_NAMES[decode(*masks)] for masks in product(*slots)}
        possible.update(feasible)
        verdicts.append("undefined_level" if uncertain else next(iter(feasible)))
    return dict(
        fault=name,
        physical=position,
        verdict=verdicts[0] if len(set(verdicts)) == 1 else "timing_dependent",
        possible_digital_decodes=sorted(possible),
        voltages_V=[[round(v, 5) for v in p] for p in raw],
        led_current_mA=[round(1000 * result[n], 4) for n in ("ieng", "irel")],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default="ngspice")
    parser.add_argument("--out", type=Path, default=HERE / "review/electrical.json")
    args = parser.parse_args()
    runs = []
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        decode = native_decoder(temp)

        def check(fault, position, **changes):
            record = simulated_case(args.ngspice, temp, decode, fault, position, **changes)
            runs.append(record)
            return record["verdict"]

        expected = dict(
            engaged="engaged", released="released", occluded="transition", flag_absent="invalid"
        )
        for position in END_STATES:
            assert check("healthy nominal", position) == expected[position]
            assert (
                check(
                    "assumed minimum transfer, slow and leaky",
                    position,
                    settings=dict(
                        supply=3.135,
                        series=242.4,
                        pull=99000.0,
                        driver=50.0,
                        ctr=0.012,
                        tau=100e-6,
                        cap=180e-12,
                        dark=1.1e-6,
                    ),
                )
                == expected[position]
            )
            assert (
                check(
                    "assumed high rail, high transfer",
                    position,
                    settings=dict(
                        supply=3.465, series=237.6, pull=101000.0, driver=15.0, ctr=0.085, tau=90e-6
                    ),
                )
                == expected[position]
            )
            for pin in range(1, 6):
                check(f"wire {pin} open", position, opens=(pin,))
            check("whole pickup disconnected", position, opens=range(1, 6))
            for source in ["Veng", "Vrel"]:
                for level in [0, 1]:
                    check(f"{source} stuck {level}", position, stuck=(source, level))
            for a, b in combinations(range(1, 6), 2):
                check(f"wire {a} to {b} short", position, bridge=(a, b))
            for net in ["se", "sr"]:
                check(f"{net} short to V3V3", position, extras=f"Rclamp {net} dd .25")
            for label, swap in [
                ("emitters exchanged", [(1, 5)]),
                ("collectors exchanged", [(2, 4)]),
                ("both channel pairs exchanged", [(1, 5), (2, 4)]),
            ]:
                check(label, position, swap=swap)
            assert (
                check(
                    "MCU reset high impedance, 1 uA leak per LED",
                    position,
                    settings={"driver": 50e6},
                    extras="IleakE dd me 1u\nIleakR dd mr 1u",
                )
                == "transition"
            )
        for position in ("engaged", "released"):
            check("insufficient optical transmission", position, settings={"ctr": 0.00025})
            check("assumed excess ambient light", position, settings={"dark": 50e-6})
    protected = [
        r
        for r in runs
        if r["physical"] in ("released", "occluded") and r["fault"] != "both channel pairs exchanged"
    ]
    uncertain_engaged = [r for r in protected if "engaged" in r["possible_digital_decodes"]]
    assert not uncertain_engaged, [(r["physical"], r["fault"]) for r in uncertain_engaged]
    alias = [r for r in runs if r["physical"] != "engaged" and "engaged" in r["possible_digital_decodes"]]
    assert any(r["fault"] == "both channel pairs exchanged" and r["physical"] == "released" for r in alias)
    assert any(r["physical"] == "flag_absent" for r in alias)
    version = subprocess.check_output([args.ngspice, "-v"], text=True)
    index = {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in (
            HERE / "pickup.cir",
            HERE / "main/pod-clutch.kicad_pcb",
            HERE / "head/clutch-head.kicad_pcb",
            FIRMWARE / "clutch.h",
            Path(__file__),
        )
    }
    summary = dict(
        ngspice=next(l.strip("* ") for l in version.splitlines() if "ngspice-" in l),
        scope="Circuit simulation with assumed optical transfer and actual compiled STM32 challenge decoder. No assembled unit measured.",
        total_cases=len(runs),
        verdict_counts=dict(Counter(r["verdict"] for r in runs)),
        released_or_occluded_trials_excluding_complete_channel_exchange=len(protected),
        possible_false_engaged_in_those_trials=0,
        threshold_model="Each input in the unspecified 0.30–0.70 VDD region independently takes either digital level. All combinations run through the firmware decoder.",
        known_aliases=[(r["physical"], r["fault"]) for r in alias],
        times_after_slot_ms=[0.699, 0.996],
        columns=["PA8 ENG_N V", "PA9 REL_N V"],
        hashes=index,
        cases=runs,
    )
    args.out.write_text(json.dumps(summary, indent=2) + "\n")
    print("cases", len(runs), "protected", len(protected), "known aliases", summary["known_aliases"])


if __name__ == "__main__":
    main()
