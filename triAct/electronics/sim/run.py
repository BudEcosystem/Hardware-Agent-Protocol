"""Run the SPICE test matrix and write a deterministic, machine-readable report."""

import argparse
import itertools
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np


HERE = Path(__file__).resolve().parent
FAULT_HIGH = "PWL(0 0 29.99m 0 30m 1 64.99m 1 65m 0)"
FAULT_LOW = "PWL(0 1 29.99m 1 30m 0 64.99m 0 65m 1)"


def transient(engine, work, template, name, variables):
    source = (HERE / template).read_text()
    data = work / (name + ".dat")
    for key, value in {**variables, "output": data}.items():
        source = source.replace("@" + key, str(value))
    if "@" in source:
        raise ValueError("Unbound template variable in " + name)
    deck = work / (name + ".cir")
    deck.write_text(source)
    proc = subprocess.run(
        [engine, "-b", str(deck)], text=True, capture_output=True, cwd=work
    )
    if proc.returncode or not data.exists() or "aborted" in proc.stderr:
        raise ValueError(f"{name}: {proc.stdout[-800:]} {proc.stderr[-800:]}")
    values = np.loadtxt(data, skiprows=1)
    if len(values) < 100 or np.any(~np.isfinite(values)):
        raise ValueError("Incomplete transient: " + name)
    return values.T


def first_below(time, wave, value, start, end):
    hits = np.flatnonzero((time >= start) & (time < end) & (wave < value))
    return round(float((time[hits[0]] - start) * 1000), 3) if hits.size else None


def focus(engine, work):
    base = dict(
        include_params="",
        source="12",
        datum="1",
        ceiling="1",
        shorted="0",
        overload="0",
        **{"global": "1"},
    )
    cases = {
        "healthy": {},
        "datum_open_or_broken_wire": {"datum": FAULT_LOW},
        "ceiling_open_or_broken_wire": {"ceiling": FAULT_LOW},
        "datum_cable_pair_shorted": {"shorted": FAULT_HIGH},
        "manual_stop": {"global": FAULT_LOW},
        "input_brownout": {"source": "PWL(0 12 29.99m 12 30m 8 64.99m 8 65m 12)"},
        "worst_light_load_slow_relay": {
            "ceiling": FAULT_LOW,
            "include_params": ".param light=1 late=1",
        },
        "welded_no_contact_efuse_healthy_light_load": {
            "ceiling": FAULT_LOW,
            "include_params": ".param light=1 welded=1",
        },
        "welded_no_and_shorted_efuse": {
            "ceiling": FAULT_LOW,
            "include_params": ".param welded=2",
        },
        "log_to_vm_crossfeed_on_trip": {
            "ceiling": FAULT_LOW,
            "include_params": ".param bypass=1",
        },
        "single_vm_output_short": {"overload": FAULT_HIGH},
        "welded_nc_limit_switch": {},  # Actuation leaves the contact closed.
    }
    results = {}
    for name, changes in cases.items():
        t, datum, ceiling, permit, vm1, vm2, vm3, log1, vin = transient(
            engine, work, "focus.cir", name, {**base, **changes}
        )

        def at(v, ms):
            return round(float(np.interp(ms / 1000, t, v)), 4)

        def sample(ms):
            return dict(
                zip(
                    ("vm1_V", "vm2_V", "vm3_V", "log1_V", "permit"),
                    [at(v, ms) for v in (vm1, vm2, vm3, log1, permit)],
                )
            )

        assert at(vm1, 22) > 11 and at(vm2, 22) > 11 and at(vm3, 22) > 11, name
        assert t[-1] > 0.1099 and at(vm2, 105) > 11, name
        fault = sample(55)
        if name in {"healthy", "welded_nc_limit_switch"}:
            assert fault["vm1_V"] > 11 and fault["permit"] > 0.9, name
        elif name == "single_vm_output_short":
            assert fault["vm1_V"] < 0.1 and fault["vm2_V"] > 11, name
        else:
            assert fault["permit"] < 0.1 and at(permit, 82) < 0.1, name
            assert fault["vm2_V"] < 1, name
            if name == "welded_no_and_shorted_efuse":
                assert fault["vm1_V"] > 11, name
            elif name == "log_to_vm_crossfeed_on_trip":
                assert 1.5 < fault["vm1_V"] < 3 and fault["log1_V"] < 3, name
            elif "welded_no_contact" not in name:
                assert fault["vm1_V"] < 1, name
            if name in {"manual_stop", "input_brownout"}:
                assert fault["vm3_V"] < 1, name
            else:
                assert fault["vm3_V"] > 11, name
        results[name] = {
            "loop_V_datum_ceiling_at_55ms": [at(datum, 55), at(ceiling, 55)],
            "during_55ms": fault,
            "after_restore_before_rearm_82ms": sample(82),
            "after_manual_edge_105ms": sample(105),
            "trip_to_vm1_below_9V_ms": first_below(t, vm1, 9, 0.03, 0.089),
            "trip_to_vm1_below_1V_ms": first_below(t, vm1, 1, 0.03, 0.089),
        }
    return results


def windings(engine, work):
    rows = []
    for volts, inductance in itertools.product((10.5, 12), (2, 8, 24)):
        variables = {"include_params": f".param Vs={volts} Lph={inductance}m"}
        t, current, rail, source = transient(
            engine, work, "winding.cir", f"phase_{volts}_{inductance}", variables
        )
        assert t[-1] > 0.0199
        run = (t >= 0.007) & (t <= 0.011)
        assert 0.122 < current[run].min() < current[run].max() < 0.142
        reaches = np.flatnonzero((t >= 0.001) & (current >= 0.12))
        assert reaches.size and abs(current[-1]) < 0.001
        rows.append(
            {
                "supply_V": volts,
                "assumed_L_mH": inductance,
                "phase_current_range_mA": [
                    round(1000 * float(v), 2)
                    for v in (current[run].min(), current[run].max())
                ],
                "rise_to_120mA_ms": round((float(t[reaches[0]]) - 0.001) * 1000, 4),
                "release_to_1mA_ms": first_below(t, current, 0.001, 0.012, 0.020),
            }
        )
    return rows


def power_budget():
    # Current at 12 V isolated secondary terminals, excluding hub relay coils.
    per_axis_W = 12 * (0.15 + 0.045 + 0.015)
    condition_W = 9 * per_axis_W / 0.80 + 9 * 0.15 + 6 + 14
    all_limits_W = 9 * 12 * (0.30 + 0.10 + 0.015) / 0.80 + 9 * 0.15 + 6 + 14
    return {
        "representative_nine_axes_W_each_secondary": round(per_axis_W, 2),
        "combined_input_budget_W": round(condition_W, 2),
        "combined_at_12V_A": round(condition_W / 12, 3),
        "all_branches_at_nominal_current_limits_W": round(all_limits_W, 2),
        "all_limits_exceeds_60W": all_limits_W > 60,
    }


def supply(engine, work, budget):
    t, bus, current = transient(engine, work, "supply.cir", "supply", {})
    rows = {}
    for ms, label in ((15, "working"), (40, "all_limits_resistive"), (65, "restored")):
        v = round(float(np.interp(ms / 1000, t, bus)), 3)
        a = round(float(-np.interp(ms / 1000, t, current)), 3)
        rows[label] = {"rail_V": v, "supply_A": a}
    assert rows["working"]["rail_V"] > 11
    assert rows["all_limits_resistive"]["rail_V"] < 9.8
    assert rows["all_limits_resistive"]["supply_A"] == 5
    assert rows["restored"] == rows["working"]
    # Keep the netlist's explicit resistor values synchronized with the budgets.
    assert abs(budget["combined_input_budget_W"] - 49.70) < 0.001
    assert abs(budget["all_branches_at_nominal_current_limits_W"] - 77.38) < 0.001
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default="ngspice")
    parser.add_argument("--out", type=Path, default=HERE / "results.json")
    args = parser.parse_args()
    engine = shutil.which(args.ngspice)
    if engine is None:
        parser.error("Install ngspice or supply --ngspice /path/to/ngspice")
    with tempfile.TemporaryDirectory() as workspace:
        work = Path(workspace)
        budget = power_budget()
        result = dict(
            model="R4 circuit-level engineering examples, ngspice",
            focus=focus(engine, work),
            phase=windings(engine, work),
            power=budget,
            supply=supply(engine, work, budget),
        )
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
