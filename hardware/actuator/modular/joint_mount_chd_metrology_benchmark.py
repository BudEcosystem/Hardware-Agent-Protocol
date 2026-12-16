"""Exercise the raw metrology pipeline using traceable synthetic ground truth."""

import json
from math import ceil, degrees, radians, tan

import numpy as np

from joint_mount_chd_metrology_readout import OUT, convert, readout, write_csv


def rows_for(stiffness):
    rng = np.random.default_rng(731)
    data = []
    for split, targets in [("fit", (-20, 0, 20)), ("check", (-17, 1, 19))]:
        for n, target in enumerate(targets):
            for approach in [-1, 1]:
                for torque in [-8, 0, 8]:
                    direction = int(np.sign(torque))
                    force = abs(torque) * 5
                    # A traceable index supplies the absolute master datum at each station.
                    # Both approach branches use the same master for a given station.
                    datum = target + 0.013
                    count = round((target % 360) * 65536 / 360) % 65536
                    absolute = (
                        target + (0.4 - approach) / 60 + degrees(torque / stiffness)
                    )
                    stator = 0.09 * direction
                    angle = radians(absolute - datum + stator / 60)
                    common = rng.uniform(-0.024, 0.024)
                    offsets = (0.17, -0.13)
                    raw_heads = [
                        base
                        + common
                        + 8 * (1 / np.cos(angle) - 1)
                        + side * 80 * tan(angle)
                        + rng.uniform(-0.0009, 0.0009)
                        for base, side in zip(offsets, [-1, 1])
                    ]
                    data.append(
                        dict(
                            joint_serial=f"SYNTHETIC-K{stiffness}",
                            fixture_id="CHD-CROSS-SIM",
                            reference_instrument="SYNTHETIC paired linear heads and independent angular master",
                            torque_instrument="SYNTHETIC dual tension",
                            thermal_condition="simulated cold",
                            temperature_c=22,
                            target_deg=target,
                            run_id=f"{split}-{n}",
                            split=split,
                            approach_sign=approach,
                            reported_count=count,
                            probe_span_mm=160,
                            load_radius_mm=100,
                            external_datum_deg=datum,
                            stator_motion_arcmin=stator,
                            plus_tare_mm=offsets[0],
                            minus_tare_mm=offsets[1],
                            plus_read_mm=raw_heads[0],
                            minus_read_mm=raw_heads[1],
                            load_direction=direction,
                            plus_force_n=force,
                            minus_force_n=force,
                            plus_line_offset_deg=0,
                            minus_line_offset_deg=0,
                        )
                    )
    return data


def run():
    fea = json.loads((OUT / "elasticity.json").read_text())
    peak = max(
        abs(t["probe_arcmin"])
        for m in fea
        for model in m["models"].values()
        for t in model["trials"]
    )
    # Engineering allowance above the modeled values. The bench needs a rigid-master check.
    limits = dict(
        head_error_mm=0.001,
        tare_error_mm=0.001,
        span_error_mm=0.02,
        datum_error_arcmin=0.05,
        stator_error_arcmin=0.05,
        plate_allowance_arcmin=ceil((peak * 1.2 + 0.01) * 100) / 100,
        radius_error_mm=0.05,
        line_error_deg=0.5,
        force_error_n=0.1,
        head_force_difference_n=0.2,
        max_net_pull_n=2,
        max_travel_deg=0.5,
    )
    cal = OUT / "example-limits.json"
    cal.write_text(json.dumps(limits, indent=2) + "\n")
    results = {}
    for stiffness in (5000, 13000):
        raw = OUT / f"synthetic-{stiffness}-raw.csv"
        observations = OUT / f"synthetic-{stiffness}-observations.csv"
        rows = rows_for(stiffness)
        write_csv(raw, rows)
        fit = convert(raw, cal, observations)
        for field, truth in [
            ("torsional_stiffness_nm_rad", stiffness),
            ("datum_arcmin", 0.4),
            ("reversal_width_arcmin", 2),
        ]:
            low, high = fit[field]
            assert low <= truth <= high
        assert fit["holdout_consistent"]
        results[str(stiffness)] = fit
    assert (
        results["5000"]["torsional_stiffness_nm_rad"][1]
        < results["13000"]["torsional_stiffness_nm_rad"][0]
    )
    rows[-1]["plus_read_mm"] += 0.12
    raw = OUT / "synthetic-holdout-fault.csv"
    write_csv(raw, rows)
    fault = convert(raw, cal, OUT / "synthetic-holdout-fault-observations.csv")
    assert not fault["holdout_consistent"]
    trials = {}
    for label, change in [
        ("net_pull", dict(plus_force_n=43)),
        ("target_travel", dict(plus_read_mm=3.0)),
        ("negative_pull", dict(minus_force_n=-1)),
        ("bad_line", dict(plus_line_offset_deg=7)),
        ("nan_read", dict(plus_read_mm="nan")),
    ]:
        try:
            readout(
                {
                    **rows[-2],
                    "load_direction": 1,
                    "plus_force_n": 40,
                    "minus_force_n": 40,
                    **change,
                },
                limits,
            )
        except ValueError as exc:
            trials[label] = str(exc)
        else:
            raise AssertionError(label)
    results["faults"] = dict(holdout=fault, invalid_inputs=trials)
    (OUT / "synthetic-validation.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    run()
