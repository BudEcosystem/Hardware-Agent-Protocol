"""Exercise the board's actual inhibit dividers, MOSFET connections and ADC clamp.

Run with Python 3 and ngspice. The supervisor and MOSFETs are idealized. This
checks static circuit behavior only. The controller release timer and physical
motor stop are intentionally outside the DC operating-point experiment.
"""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

TEMPLATE = """TriAct pod DC inhibit check
VVM vm 0 {vm}
VREG supply 0 3.3
VLOG log 0 {log}
VGPIO arm_src 0 {arm}
SREG supply v3 log 0 reg_model
SGPIO arm_src arm_mcu log 0 reg_model
R12 arm_mcu 0 100k
R25 v3 0 1k
R20 vm adc 100k
R21 adc 0 22k
DADC adc v3 mcu_clamp
.model mcu_clamp D(Is=1e-10 N=1)
R7 vm sense 215k
R8 sense 0 10k
R9 vm sleep 33k
R10 sleep 0 12k
Rdriver sleep 0 330k
R11 vm lock 100k
SQ2 lock 0 arm_mcu 0 mos_model
SQ1 sleep 0 lock 0 mos_model
Bsuper veto 0 V=(V(v3)>1.0 && V(sense)<0.405) ? 3.3 : 0
Sreset sleep 0 veto 0 mos_model
.model reg_model SW(Ron=1m Roff=1e12 Vt=0.60 Vh=0)
.model mos_model SW(Ron=5 Roff=1e12 Vt=1.50 Vh=0)
.control
op
set wr_vecnames
set wr_singlescale
wrdata {out} v(sleep) v(v3) v(adc)
quit
.endc
.end
"""
CASES = [
    ('energized_permit_withheld', 12, 3.3, 0, False),
    ('energized_permit_present', 12, 3.3, 3.3, True),
    ('below_comp_threshold_permit_stuck_high', 8.8, 3.3, 3.3, False),
    ('above_comp_threshold_permit_present', 9.3, 3.3, 3.3, True),
    ('hardware_cut_logic_alive', 0, 3.3, 3.3, False),
    ('logic_lost_motor_rail_present', 12, 0, 0, False),
    ('all_inputs_unpowered', 0, 0, 0, False),
]


def evaluate(binary):
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / 'model.cir'
        output = Path(tmp) / 'op.txt'
        for scenario, vm, log, arm, expected in CASES:
            source.write_text(TEMPLATE.format(vm=vm, log=log, arm=arm, out=output))
            subprocess.run([binary, '-b', str(source)], check=True, capture_output=True)
            _, sleep, v3, adc = map(float, output.read_text().splitlines()[-1].split())
            assert sleep >= 1.5 if expected else sleep <= .60, (scenario, sleep)
            if log == 0:
                assert v3 < .20, (scenario, v3)
            results.append({'case': scenario, 'VM_SW_V': vm, 'nSLEEP_V': round(sleep, 4),
                            'LOG3V3_V': round(v3, 4), 'VM_ADC_V': round(adc, 4)})
    return {'model': 'Static DC, ideal switches and supervisor, representative ADC clamp',
            'cases': results, 'nominal_vm_trip_V': .405 * (215 + 10) / 10,
            'nominal_dvdd_V': 5, 'nominal_vref_V': round(5 * 10 / 126.2, 6),
            'nominal_full_scale_A': round(5 * 10 / 126.2 / 3, 6)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ngspice', default='ngspice')
    args = parser.parse_args()
    print(json.dumps(evaluate(args.ngspice), indent=2))
