"""Independent switched-load check in ngspice; vendor dynamic models are not supplied."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path


def run_case(binary, directory, label, a, b, source=11.6, drain="24", broken=False):
    # Each closed contact uses the catalog 180 mOhm limit. One open channel
    # gives <=10 uA at 12.6 V. The 470 mA-class operating case is a resistor.
    # Efuse is represented by its 250 mOhm hot on-state and local V3 loss.
    high_on = "PWL(0 0 5m 0 5.001m 1 100m 1 100.001m 0)"
    waves = {"good": high_on, "short": "1", "open": "0"}
    template = f"""AX09 {label} -- passive load / normal on-state eFuse equivalent
Vsrc p 0 {source}
Rwire p q .30
Rfuse q in .22
Va a 0 {waves[a]}
Vb b 0 {waves[b]}
Vhk hk 0 {0 if broken else 3.3}
Sa in mid a 0 photo
Sb mid pin b 0 photo
.model photo SW(Ron=.18 Roff=1.26Meg Vt=.5 Vh=.05)
Sef pin out hk 0 ef
.model ef SW(Ron=.25 Roff=10Meg Vt=1.65 Vh=.1)
Cin pin 0 1u
Cout out 0 1u
Rbleed out 0 680
Rdiv1 out tap 243k
Rdiv2 tap 0 10k
Rcable out terminal .10
Dtile terminal converter ss
.model ss D(Is=40n Rs=.08 N=1)
Rload converter 0 {drain}
Cinput converter 0 47u
.tran .10m 140m
.control
run
meas tran vboard find v(out) at=90m
meas tran vconv find v(converter) at=90m
meas tran vsense find v(tap) at=90m
meas tran retained find v(out) at=139m
quit
.endc
.end
"""
    path = directory / (label + ".cir")
    path.write_text(template)
    p = subprocess.run(
        [binary, "-b", str(path)], capture_output=True, text=True, check=True
    )
    fields = {}
    for line in p.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            if k.strip() in ("vboard", "vconv", "vsense", "retained"):
                fields[k.strip()] = float(v.strip().split()[0])
    assert len(fields) == 4, (p.stdout, p.stderr)
    return fields


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--ngspice", default="ngspice")
    opt = arg.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        d = Path(temp)
        cases = {}
        for name, a, b in [
            ("healthy", "good", "good"),
            ("XA_short", "short", "good"),
            ("XB_short", "good", "short"),
            ("XA_open", "open", "good"),
            ("XB_open", "good", "open"),
            ("both_short", "short", "short"),
        ]:
            cases[name] = run_case(opt.ngspice, d, name, a, b)
        cases["HK_lost"] = run_case(
            opt.ngspice, d, "HK_lost", "good", "good", broken=True
        )
        cases["brownout"] = run_case(
            opt.ngspice, d, "brownout", "good", "good", source=9.7
        )
        cases["idle_drain_only"] = run_case(
            opt.ngspice, d, "idle_drain_only", "good", "good", drain="10Meg"
        )
        for label in ["healthy", "XA_short", "XB_short"]:
            assert (
                cases[label]["vboard"] >= 10.98
                and cases[label]["vconv"] > 9
                and cases[label]["retained"] < 0.02
            )
        for label in ["XA_open", "XB_open", "HK_lost"]:
            assert cases[label]["vboard"] < 0.02
        assert cases["both_short"]["retained"] > 10.98
        assert cases["brownout"]["vboard"] < 9.845
        assert cases["idle_drain_only"]["retained"] < 0.1
    print(
        json.dumps(
            {
                "solver": "ngspice 42",
                "scope": "Ideal digital inputs, fixed ohmic contact/eFuse models, SS14 behavioral substitute and 47uF converter load. No hardware timing qualification.",
                "contact_cut_s": 0.100,
                "cases": cases,
            },
            indent=2,
        )
    )
