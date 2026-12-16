"""Exercise the recovery power envelope in ngspice and independently integrate the branch currents."""

import argparse
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

import numpy as np

from joint_mount_chd_dc_bus import DT, read, storage, acceptance
from joint_mount_chd_dc_capture import analyze, COLUMNS, load


from dc_link_spice_model import netlist


def exercise_window(w, dt, bin_size, initial_v, dest, prefix, executable):
    signed = w.sum(axis=1)
    initial_j = 0.5 * 0.0022 * (initial_v**2 - 48.0**2)
    cumulative = np.r_[initial_j, initial_j + np.cumsum(-signed)]
    reflected = cumulative - np.minimum(0, np.minimum.accumulate(cumulative))
    peak = float(np.sqrt(48.0**2 + 2 * reflected.max() / 0.0022))
    report = {}
    for mode, shunt in [("open", False), ("shunt", True)]:
        case = prefix + mode
        path = dest / (case + ".cir")
        path.write_text(netlist(w, shunt, dt, bin_size, initial_v))
        with TemporaryDirectory() as scratch, (dest / (case + ".log")).open("w") as log:
            subprocess.run(
                [str(executable), "-b", str(path.resolve())],
                cwd=scratch,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
            wave = np.loadtxt(Path(scratch) / "measurements.dat")
        assert abs(wave[-1, 0] - len(w) * dt) < 1e-8
        stats = analyze(wave, 0.0022)

        # Measure energy in every signed branch independently of the bus capacitor calculation.
        np.testing.assert_allclose(
            stats["drive_signed_input_j"], w.sum(axis=0), atol=0.0001, rtol=0
        )
        assert stats["max_prefix_balance_error_j"] < 0.002
        if shunt:
            assert 51.999 <= stats["peak_link_v"] < 52.01 and stats["shunt_j"] > 0
        else:
            assert (
                abs(stats["peak_link_v"] - peak) < 0.015 and stats["shunt_j"] < 0.0001
            )
        # Retain the full source/branch measurement set in the documented CSV format.
        file = dest / (case + "-capture.csv.gz")
        # Make the compressed artifact deterministic across offline replays.
        with file.open("wb") as raw, gzip.GzipFile(
            fileobj=raw, mode="wb", mtime=0
        ) as gz:
            np.savetxt(
                gz,
                wave,
                delimiter=",",
                header=",".join(COLUMNS),
                comments="",
                fmt="%.15g",
            )
        measured = analyze(load(file), 0.0022)
        for key in stats:
            np.testing.assert_allclose(measured[key], stats[key], atol=1e-9, rtol=1e-9)
        report[case] = dict(
            measured=measured,
            initial_v=initial_v,
            signed_tick_s=dt,
            bin_ticks=bin_size,
            netlist_sha256=acceptance.digest(path),
            capture_sha256=acceptance.digest(file),
        )
    return report


def run(folder, executable):
    source = folder / "recovery"
    data = read(source / "bus.json")
    a, b = data["scenarios"]["lossless"]["peak_window_ticks"]
    with np.load(source / "ticks.npz") as z:
        w = z["shaft_work_j"][a:b]
    assert len(w) > 0 and storage(w.sum(axis=1))[-1] > 0
    dest = folder / "circuit"
    dest.mkdir(exist_ok=True)
    report = {}
    report = exercise_window(w, DT, 5, 48.0, dest, "", executable)
    from joint_mount_chd_dc_stop import stop
    from joint_mount_chd_shaft_work import (
        CASE,
        SOURCES,
        CandidateLayout,
        LAYOUT,
        InclinedMount,
        candidate_scene,
    )
    import mujoco

    stop_report = read(folder / "inspection/stop-summary.json")
    witness = stop_report["worst"]["peak_storage_j"]
    live = read(SOURCES["inspection"] / CASE / "result.json")
    model = mujoco.MjModel.from_xml_string(
        candidate_scene(CandidateLayout.read(LAYOUT), live["station_angles_deg"])[0]
    )
    model.opt.gravity[:] = InclinedMount(2, 170).gravity
    w_stop, _, dt, _, _, _ = stop(
        model,
        mujoco.MjData(model),
        np.array(witness["initial_q_rad"]),
        np.array(witness["initial_v_rad_s"]),
        witness["rate_deg_s2"],
    )
    assert abs(storage(w_stop.sum(axis=1)).max() - witness["peak_storage_j"]) < 1e-12
    report.update(exercise_window(w_stop, dt, 1, 51.9, dest, "stop-", executable))
    acceptance.save(
        dest / "comparison.json",
        dict(
            source_sha256=data["source_sha256"],
            source_ticks=[a, b],
            stop_witness=witness,
            stop_source_sha256=stop_report["source_sha256"],
            circuit_sample_limit_s=0.0002,
            recovery_power_bin_s=0.010,
            nominal_v=48,
            effective_capacitance_uf=2200,
            shunt_model=dict(
                switch_on_v=52, switch_off_v=51, resistance_ohm=220, switch_on_ohm=0.05
            ),
            cases=report,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--ngspice", default="ngspice")
    args = p.parse_args()
    run(args.folder, args.ngspice)
