"""Screen a shared CHD DC link from synchronized, signed joint work increments."""

import argparse
import csv
from pathlib import Path

import numpy as np

from joint_mount_chd_shaft_work import read, acceptance, DT

from dc_link_energy import CASES, NOMINAL_V, dc_increments, report, sink_requirement, storage


def analyze(folder):
    identity = read(folder / "work.json")
    assert (
        identity["traces_sha256"] == acceptance.digest(folder / "ticks.npz")
        and identity["dt_s"] == DT
    )
    ops = identity["operations"]
    with np.load(folder / "ticks.npz") as z:
        work = z["shaft_work_j"]
        assert work.shape[1] == 4 and ops[-1]["stop_tick"] == len(work)
        force_work = 10 * z["tool_chords_m"].max(axis=1)
        np.testing.assert_allclose(
            work, z["torque_nm"] * z["speed_rad_s"] * DT, rtol=1e-8, atol=1e-13
        )
    scenarios = {
        key: dc_increments(work, DT, *factors) for key, factors in CASES.items()
    }
    # Prescribed upstream rigid kinematics; discrete force-work at a fixed location
    # is affine along the tool and its norm is bounded by the two endpoints.
    engaged_chords = np.zeros(len(work))
    for op in ops:
        if op["phase"].startswith("turn "):
            span = slice(op["first_tick"], op["stop_tick"])
            engaged_chords[span] = force_work[span]
    scenarios["assisting-10n-during-turns"] = scenarios["lossless"] - engaged_chords
    scenarios["assisting-10n"] = scenarios["lossless"] - force_work
    summary = {k: report(draw, DT) for k, draw in scenarios.items()}
    for key, row in summary.items():
        row["sink_capacity_w_for_2200uf_52v"] = sink_requirement(
            scenarios[key], DT, 0.0022, 52.0
        )
        a, b = row["peak_window_ticks"]
        row["operations_in_peak_window"] = [
            op for op in ops if op["first_tick"] < b and op["stop_tick"] > a
        ]
    returns = np.maximum(-work, 0).sum(axis=1)
    imports = np.maximum(work, 0).sum(axis=1)
    canceled = float(np.minimum(returns, imports).sum())
    worst_tick = int(np.argmin(scenarios["lossless"]))
    recovery = None
    if identity["work_order"] == "recovery":
        withdraw, park = ops[-2:]
        assert [x["phase"] for x in (withdraw, park)] == ["withdraw focus", "park"]
        start = withdraw["first_tick"]
        stored = storage(scenarios["lossless"])
        recovery = dict(
            source_operations=[withdraw["operation"], park["operation"]],
            stored_at_request_j=float(stored[start]),
            from_48v_at_withdrawal=report(scenarios["lossless"][start:], DT),
            end_energy_with_carried_initial_charge_j=float(stored[-1]),
        )
    return (
        dict(
            source_sha256=identity["traces_sha256"],
            work_order=identity["work_order"],
            ticks=len(work),
            active_seconds=len(work) * DT,
            total_joint_negative_work_j=float(returns.sum()),
            total_joint_positive_work_j=float(imports.sum()),
            simultaneous_cross_axis_consumption_j=canceled,
            peak_return_tick=worst_tick,
            signed_shaft_w_at_peak_return=(work[worst_tick] / DT).tolist(),
            scenarios=summary,
            recovery=recovery,
        ),
        scenarios,
    )


def run(folder):
    result, scenarios = analyze(folder)
    with (folder / "work-by-operation.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "HMS operation",
                "phase",
                "duration s",
                "joint-net draw J",
                "joint-net return J",
                "peak return W",
                "peak storage from 48 V at operation start J",
            ]
        )
        for op in read(folder / "work.json")["operations"]:
            w = scenarios["lossless"][op["first_tick"] : op["stop_tick"]]
            r = report(w, DT)
            writer.writerow(
                [
                    op["operation"],
                    op["phase"],
                    len(w) * DT,
                    float(np.maximum(w, 0).sum()),
                    r["gross_net_return_j"],
                    r["peak_net_return_w"],
                    r["peak_stored_j"],
                ]
            )
    acceptance.save(folder / "bus.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    run(p.parse_args().folder)
