"""Calculate guarded branch targets and component loads from the local BOM."""
import csv,math
from pathlib import Path
BASE=Path(__file__).resolve().parent

def run():
    with (BASE/'bom.csv').open() as handle:
        values={r['Reference']:r['Value'] for r in csv.DictReader(handle)}
    def ohm(r):
        word=values[r].split()[0]
        return float(word[:-1])*1000 if word.endswith('k') else float(word.rstrip('R'))
    assert values['U8']=='TMR 1212' and values['U1']=='TMR 6-1212'
    hk_ilim,vm_ilim=12000/ohm('R10'),12000/ohm('R14')
    assert hk_ilim==.1 and .298<vm_ilim<.299
    nom_ext_hk_limit=.36
    # Acceptance currents to measure on the live ports; rail ILIM != allocated normal load.
    pod_cont=.080; logic3v=.100
    hk_output=pod_cont*12+logic3v*3.3/.80+.030
    min_input=10.8-.50
    hk_input=hk_output/(min_input*.76)+.010
    rest=.105
    assert hk_input+rest<.30 and hk_output<2.
    emergency_hk=(hk_ilim*12+logic3v*3.3/.80+.030)/(min_input*.76)+.010
    assert emergency_hk+rest<.33
    coil=12/960
    vm_total=(vm_ilim+coil+.003)*12
    relay_worst_ohm=10+10
    gnd_lift=12/(960+relay_worst_ohm)*10
    assert vm_total<6 and 3.15-gnd_lift>2.75
    c=22e-6;r=ohm('R16')
    return {'eFuse_nominal_A':{'logic':hk_ilim,'motion':round(vm_ilim,4)},
      'U8_HK_output_W_at_80mA_pod_100mA_field_3V3':round(hk_output,4),
      'U8_HK_input_A_at_10_8V_0_50V_diode_76pct_plus_10mA':round(hk_input,4),
      'maximum_other_loader_HK_acceptance_A':rest,'shared_HK_operating_A':round(hk_input+rest,4),
      'shared_HK_at_100mA_pod_A':round(emergency_hk+rest,4),'hub_HK_nominal_limit_A':nom_ext_hk_limit,
      'U8_catalog_12V_input_full_load_max_A':.242,'remaining_HK_under_0_36_at_catalog_full_load_A':.118,
      'U1_motion_output_W_near_nominal_eFuse_limit':round(vm_total,4),
      'U1_motion_input_A_at_10_8V_0_50V_diode_80pct_plus_20mA':round(vm_total/(min_input*.80)+.020,4),
      '12V_nominal_coil_mA':round(1000*coil,3),'Q4_gate_V_from_12V':round(12*ohm('R21')/(ohm('R20')+ohm('R21')),3),
      'worst_gate_lift_for_Q1_Q2_V_at_12V_10ohm_each':round(gnd_lift,4),
      'U7_SHDN_approx_on_V':round(12*ohm('R19')/(ohm('R19')+ohm('R18')),3),
      'U7_SHDN_off_max_V_assuming_10uA_pullup':10e-6*ohm('R19')*1.01,
      'R16_initial_12V_W':round(144/r,3),'R16_energy_22uF_mJ':round(c*144*500,3),
      'ideal_22uF_12_to_1V_ms_after_NC_closure':round(r*c*math.log(12)*1000,3),
      'scope':'Guarded arithmetic, including assumed converter efficiencies and a concurrent load reservation for the remainder of the loader. Measure both supply branches, UVLO, inrush and cold/hot limits. The worst catalog input and startup waveforms have not been demonstrated together.'}
