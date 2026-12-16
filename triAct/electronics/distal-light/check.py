"""Run both branches and compare operating-point simulations with passive DC bounds."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
NOMINAL = dict(
    VS=5,
    RFEED=0.15,
    R7=220,
    R8=220,
    L7=0.5,
    L8=0.5,
    OPEN7=0.001,
    OPEN8=0.001,
    SH7=1e12,
    SH8=1e12,
)
# Input requirements apply to this build at the source and installed temperature.
VRAIL = (4.75, 5.25)
RESISTOR = (200.0, 240.0)  # effective cold through fault-heated resistance
VF = (2.6, 4.1)  # measured envelope on the purchased, polarity-checked lamps
SHARED_MAX, BRANCH_MAX = 0.25, 1.0


def corners():
    # The worst feed-line drop bounds both branches, even with two shorts.
    short_a = VRAIL[1] / RESISTOR[0]
    common_drop = 2 * short_a * SHARED_MAX
    lowest = (VRAIL[0] - common_drop - VF[1]) / (RESISTOR[1] + BRANCH_MAX)
    highest = (VRAIL[1] - VF[0]) / RESISTOR[0]
    return dict(
        feed_V=VRAIL,
        qualified_hot_resistor_ohm=RESISTOR,
        admitted_Vf_V=VF,
        max_common_loop_ohm=SHARED_MAX,
        max_branch_loop_ohm=BRANCH_MAX,
        normal_branch_current_mA=[1000 * lowest, 1000 * highest],
        normal_resistor_max_mW=1000 * (VRAIL[1] - VF[0]) ** 2 / RESISTOR[0],
        normal_led_max_mW=1000 * VRAIL[1] ** 2 / (4 * RESISTOR[0]),
        hard_short_branch_current_max_mA=1000 * short_a,
        hard_short_resistor_max_mW=1000 * VRAIL[1] ** 2 / RESISTOR[0],
        both_shorted_source_max_mA=2000 * short_a,
        worst_common_drop_mV=1000 * common_drop,
        worst_branch_drop_mV=1000 * short_a * BRANCH_MAX,
    )


def solve(exe, base, work, changes):
    p = {**NOMINAL, **changes}
    deck = re.sub(r"^\.param.*\n", "", base, flags=re.M)
    assignments = ".param " + " ".join(
        f"{key}={value:.12g}" for key, value in p.items()
    )
    deck = deck.replace("Vsource supply", assignments + "\nVsource supply", 1)
    deck = deck.replace(
        ".end",
        """.control
set noaskquit
set wr_vecnames
set wr_singlescale
op
wrdata result.tsv v(split) i(V7) i(V8) v(lamp7) v(lamp8) v(led7) v(led8)
quit
.endc
.end""",
    )
    (work / "case.cir").write_text(deck)
    res = subprocess.run(
        [exe, "-b", "case.cir"], cwd=work, capture_output=True, text=True, timeout=12
    )
    if res.returncode or not (work / "result.tsv").is_file():
        raise RuntimeError(res.stderr + res.stdout)
    line = (work / "result.tsv").read_text().splitlines()[-1].split()
    (work / "result.tsv").unlink()
    _, split, a7, a8, lamp7, lamp8, led7, led8 = map(float, line)
    return dict(
        settings=changes,
        split_V=split,
        AX07_mA=a7 * 1000,
        AX08_mA=a8 * 1000,
        AX07_lamp_V=lamp7,
        AX08_lamp_V=lamp8,
        AX07_diode_V=led7,
        AX08_diode_V=led8,
        AX07_resistor_mW=p["R7"] * a7 * a7 * 1000,
        AX08_resistor_mW=p["R8"] * a8 * a8 * 1000,
    )


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--ngspice", default="ngspice")
    args.add_argument("--write", action="store_true")
    opt = args.parse_args()
    base = (HERE / "lighting.cir").read_text()
    limits = corners()
    cases = {
        "nominal": {},
        "low_supply_hot_resistors": dict(
            VS=4.75, R7=240, R8=240, RFEED=0.25, L7=1, L8=1
        ),
        "high_supply_cold_resistors": dict(
            VS=5.25, R7=200, R8=200, RFEED=0.001, L7=0.001, L8=0.001
        ),
        "both_return_shorts_high": dict(
            VS=5.25,
            R7=200,
            R8=200,
            RFEED=0.001,
            L7=0.001,
            L8=0.001,
            SH7=0.001,
            SH8=0.001,
        ),
    }
    for failed, other in ((7, 8), (8, 7)):
        for fault in ("open", "short"):
            cases[f"AX0{failed}_{fault}"] = {
                ("OPEN" if fault == "open" else "SH") + str(failed): 1e12
                if fault == "open"
                else 0.001
            }
            cases[f"AX0{failed}_{fault}_extreme"] = {
                "VS": 5.25,
                "RFEED": 0.001,
                "R7": 200,
                "R8": 200,
                "L7": 0.001,
                "L8": 0.001,
                ("OPEN" if fault == "open" else "SH") + str(failed): 1e12
                if fault == "open"
                else 0.001,
            }
    with tempfile.TemporaryDirectory() as td:
        rows = {
            name: solve(opt.ngspice, base, Path(td), overrides)
            for name, overrides in cases.items()
        }
    low, high = limits["normal_branch_current_mA"]
    for name, row in rows.items():
        for axis in (7, 8):
            amps, diss = row[f"AX0{axis}_mA"], row[f"AX0{axis}_resistor_mW"]
            prm = row["settings"]
            if prm.get(f"OPEN{axis}", 0) > 1e8:
                assert abs(amps) < 0.0001, (name, amps)
            elif prm.get(f"SH{axis}", 1e12) < 1:
                assert 0 < amps <= limits["hard_short_branch_current_max_mA"], (
                    name,
                    amps,
                )
            else:
                assert low <= amps <= high, (name, amps)
            assert diss <= limits["hard_short_resistor_max_mW"], (name, diss)
    # With one shared finite feed resistance, an intact branch must still
    # operate normally when its neighbour is open or shorted.
    version = subprocess.check_output([opt.ngspice, "--version"], text=True)
    receipt = dict(
        schema="triact.distal-light-dc/1",
        model="DC example; LED parameters illustrative",
        solver=re.search(r"ngspice-[^ :]+", version).group(0),
        source_sha256=sha256(base.encode()).hexdigest(),
        limits=limits,
        cases=rows,
    )
    if opt.write:
        (HERE / "review" / "dc.json").write_text(
            json.dumps(receipt, indent=2, allow_nan=False) + "\n"
        )
    print(
        f"{len(rows)} DC cases passed; nominal {rows['nominal']['AX07_mA']:.3f} mA per lamp; worst resistor short-load power {limits['hard_short_resistor_max_mW']:.3f} mW."
    )


if __name__ == "__main__":
    main()
