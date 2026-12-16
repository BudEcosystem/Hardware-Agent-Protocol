"""Exercise the released host electrical classifier with ngspice voltages and independent park contact faults."""
import argparse
import hashlib
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
witness = importlib.import_module("triAct.firmware.focus-sensor.witness")

def simulate(binary, folder, name, eol="10k", photocurrent="350u", fault="", vsys=4.85):
    conductive = "D1 A K DIR" if fault != "open_led" else "Ropen A K 1e12"
    if fault == "short_led":
        conductive = "Rshort A K .010"
    wire = f"""TriAct optical reader transient envelope
V3 V3 0 3.3
Vgate d 0 pulse(0 3.3 .65m 0.5u 0.5u 1.10m 4m)
Rgate d gate 100
Rgateoff gate 0 100k
Rled V3 A 100
{conductive}
.model DIR D(IS=1.25e-15 N=1.6)
S1 K Sh gate 0 NM
.model NM SW(RON=.055 ROFF=1e12 VT=1.9 VH=.08)
Rsh Sh 0 27
Rpull V3 C 4.7k
Reol C 0 {eol}
Iphoto C 0 pulse(0 {photocurrent} .65m 0.5u 0.5u 1.10m 4m)
R0 C adc0 1k
R1 Sh adc1 1k
R2 A adc2 1k
C0 adc0 0 1n
C1 adc1 0 1n
C2 adc2 0 1n
.tran 2u 2.6m
.control
set wr_singlescale
run
wrdata wave.txt v(adc0) v(adc1) v(adc2)
quit
.endc
.end
"""
    (folder / "case.cir").write_text(wire)
    subprocess.run([binary, "-b", "case.cir"],cwd=folder,capture_output=True,text=True,check=True)
    points = [[float(x) for x in row.split()] for row in (folder/"wave.txt").read_text().splitlines()]
    quant = lambda v: max(0,min(4095, round(v/3.3*4095)))
    phases = []
    for t in (.00052, .00130, .00235):
        nearest = min(points, key=lambda row: abs(row[0]-t))
        phases.append([quant(v) for v in nearest[1:]] + [quant(vsys/3)])
    return {"scenario":name, "adc_phases":phases, "health":witness.read_channel(phases),
            "contrast_counts":round((phases[0][0]+phases[2][0])/2-phases[1][0],1),
            "on_current_mA":round(phases[1][1]*3300/4095/27,3),
            "inferred_forward_V":round((phases[1][2]-phases[1][1])*3.3/4095,3)}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ngspice",default="ngspice")
    args=ap.parse_args()
    with tempfile.TemporaryDirectory() as t:
        settings=[("clear",{}),("blocked",{"photocurrent":"2u"}),("open_EOL",{"eol":"1e12"}),
                  ("shorted_receiver",{"eol":".05"}),("open_LED",{"fault":"open_led"}),
                  ("bypassed_LED",{"fault":"short_led"}),("low_USB",{"vsys":3.4})]
        rows=[simulate(args.ngspice,Path(t),n,**v) for n,v in settings]
    for row in rows:
        assert (row["health"]=="healthy")==(row["scenario"] in ("clear","blocked")),row
    assert rows[0]["contrast_counts"]-rows[1]["contrast_counts"]>=400
    from park_check import audit
    park_result=audit(args.ngspice)
    report={"optical":rows,"park":park_result,
            "nominal_dark_ADC0_thevenin_RC_s":1e-9*(1000+4700*10000/14700),
            "classifier_sha256":hashlib.sha256(Path(witness.__file__).read_bytes()).hexdigest(),
            "scope":"Transient diode and switch approximations, fixed representative photocurrents, ideal USB and ADC reference, no physical board or optical contrast measured. A dark receiver with an intact EOL can look blocked; traverse both states when commissioning."}
    review=HERE/"review";review.mkdir(exist_ok=True)
    (review/"signal-check.json").write_text(json.dumps(report,indent=2)+"\n")
    print([(r["scenario"],r["health"]) for r in rows])
if __name__=="__main__":main()
