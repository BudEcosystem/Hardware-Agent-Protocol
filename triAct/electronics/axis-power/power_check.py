"""Calculate nominal operating points and circuit stress from the saved assembly BOM."""

import csv
import json
import math
from pathlib import Path

BASE = Path(__file__).resolve().parent


def run():
    with (BASE / "bom.csv").open(newline="") as stream:
        values = {row["Reference"]: row["Value"] for row in csv.DictReader(stream)}

    def resistance(ref):
        value = values[ref].split()[0]
        if value.endswith("k"):
            return float(value[:-1]) * 1000
        return float(value.rstrip("R"))

    def limit_amps(ref):
        # TPS2660 section 9.3.5.1. 12 A*kOhm / R_ILIM(kOhm).
        return 12000 / resistance(ref)

    def voltage(r_hi, r_lo, threshold):
        return threshold * (1 + resistance(r_hi) / resistance(r_lo))

    v_source = 12
    motor_limit = limit_amps("R14")
    housekeeping_limit = limit_amps("R10")
    assert math.isclose(motor_limit, 0.29851, abs_tol=0.0001)
    assert math.isclose(housekeeping_limit, 0.1)
    assert resistance("R3") == 120 and resistance("R9") == resistance("R13") == 402000
    assert all(values[r] == "47nF" for r in ("C12","C13"))
    slew_v_s = 4.7e-6 * 24.6 / 47e-9
    remote_c = 22e-6
    dump = resistance("R16")
    # Budget allowance for 100mA field logic at 3.3V (bus driver operating).
    # U2's 80% efficiency is an engineering allowance, not a guaranteed minimum.
    field_aux = 0.100 * 3.3 / (v_source * 0.8) + 0.002
    coil_a = v_source / 960
    equipped = motor_limit + housekeeping_limit + field_aux + coil_a
    assert equipped < 0.5 and v_source**2 / dump > 6
    return {
        "nominal_eFuse_current_A": {"LOG12": round(housekeeping_limit,4), "VM_FUSE": round(motor_limit,4)},
        "eFuse_nominal_UVLO_V": {state:round(voltage("R7","R8",v),3) for state,v in [("rise",1.19),("fall",1.1)]},
        "dVdt_nominal_V_per_ms": round(slew_v_s/1000,4),
        "nominal_source_ramp_0_to_12V_ms": round(1000*v_source/slew_v_s,3),
        "capacitor_only_22uF_nominal_ramp_mA": round(remote_c*slew_v_s*1000,2),
        "remote_22uF_discharge": {
            "initial_current_A": round(v_source/dump,4),
            "initial_R16_power_W": round(v_source**2/dump,3),
            "stored_energy_mJ": round(1000*0.5*remote_c*v_source**2,3),
            "time_from_12_to_9V_after_NC_makes_ms_excluding_cable_and_load": round(1000*dump*remote_c*math.log(12/9),4),
        },
        "maximum_SHDN_V_with_10uA_and_R4_1pct_output_high_impedance": round(10e-6*resistance("R4")*1.01,4),
        "secondary_budget_A_nominal_load_limits_plus_assumed_aux_and_coil": round(equipped,4),
        "primary_A_per_module_at_6W_nominal_85pct_efficiency": {str(v):round(6/(v*.85),4) for v in (9,12)},
        "nine_modules_full_load_primary_A_at_12V_85pct_nominal": round(9*6/(12*.85),4),
        "scope": "Nominal node and passive stress calculations. No relay/motor contact testing, dynamic short-circuit model, efficiency guarantee or enclosure thermal measurements.",
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
