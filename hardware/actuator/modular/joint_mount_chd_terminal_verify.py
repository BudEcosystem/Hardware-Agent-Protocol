"""Check the distributed waveforms, circuit provenance and genuine HMS scope receipts offline."""

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from joint_mount_chd_terminal_review import verify
from joint_mount_chd_terminal_bus import STUDY, digest, run


def evidence(study, rebuild=None):
    folder = study / "terminals"
    results = json.loads((folder / "results.json").read_text())
    cases = results["cases"]
    assert (
        digest(study.parents[1] / "simulation/13000/layout.json")
        == results["layout_sha256"]
    )
    baseline = json.loads((study / "circuit/comparison.json").read_text())["cases"]
    for name, parent in [("stop", "stop-shunt"), ("recovery", "shunt")]:
        actual = digest(study / "circuit" / (parent + ".cir"))
        assert (
            cases[name]["parent_netlist_sha256"]
            == baseline[parent]["netlist_sha256"]
            == actual
        )
        for key in [name, name + "-lower-shunt"]:
            np.testing.assert_allclose(
                cases[key]["drive_work_j"],
                baseline[parent]["measured"]["drive_signed_input_j"],
                atol=0.0002,
                rtol=0,
            )
    for name, stats in cases.items():
        assert stats["balance_prefix_error_j"] < 0.0001
        if name.startswith("pulse-"):
            measured = np.loadtxt(folder / (name + ".csv"), delimiter=",", skiprows=1)
            np.testing.assert_allclose(
                measured[:, 1:].max(axis=0), stats["peak_v"], atol=1e-8, rtol=0
            )
        if "ode_witness" in stats:
            assert (
                max(stats["ode_witness"].values()) < 0.0002
                and stats["half_step_peak_change_v"] < 0.0001
            )
    for key in ["braking-pulse-original", "braking-pulse-lower"]:
        assert (
            cases[key]["original_power_input_sha256"]
            == cases["stop"]["parent_netlist_sha256"]
        )
        assert (
            abs(cases[key]["duration_s"] - cases[key]["pulse_start_s"] - 0.0006) < 1e-12
        )
    assert (
        max(cases["braking-pulse-lower"]["peak_v"]) + 0.05
        < 52.1
        < cases["braking-pulse-original"]["peak_v"][4]
    )
    with (folder / "sensitivity.csv").open() as f:
        sweep = list(csv.DictReader(f))
    assert {
        (int(r["j4_cap_uf"]), float(r["inductance_factor"]), int(r["edge_us"]))
        for r in sweep
    } == {(c, l, e) for c in (10, 22, 100, 220) for l in (0.5, 1, 2) for e in (2, 20)}
    assert all(
        float(r["peak_cabinet_v"]) + 0.05 <= 52.1 < float(r["peak_j4_v"])
        and float(r["lower_initial_worst_point_v"]) + 0.05 <= 52.1
        and max(
            float(r[k]) for k in ("max_balance_error_j", "lower_initial_energy_error_j")
        )
        < 1e-5
        for r in sweep
    )
    names = (
        [p.name for p in sorted(folder.glob("*.cir"))]
        + [p.name for p in sorted(folder.glob("pulse-*.csv"))]
        + ["results.json", "sensitivity.csv"]
    )
    checks = {name: digest(folder / name) for name in names}
    if rebuild:
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            run(study, dest, rebuild)
            for name, value in checks.items():
                if digest(dest / name) != value:
                    raise ValueError(f"Solver reproduction differs in {name}")
    return dict(
        named_circuits=len(cases),
        pulse_scenarios=2 * len(sweep),
        sha256=checks,
        agent=verify(folder, folder / "agent"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--study", type=Path, default=STUDY)
    p.add_argument(
        "--rebuild",
        metavar="NGSPICE",
        help="Repeat the simulations with the enrolled ngspice version and compare the numeric files",
    )
    args = p.parse_args()
    print(json.dumps(evidence(args.study, args.rebuild), indent=2))
