"""Replay load-side wrist travel and the four passive microscope shafts against camera exposures."""

import math
import numpy as np

from joint_mount_chd_shaft_work import CASE, SOURCES, acceptance, read
from joint_mount_chd_dc_bus import DT, report, sink_requirement
from shaft_drive import Parameters, Shaft


def run(folder):
    meta = read(folder / "work.json")
    optics = SOURCES[meta["work_order"]] / CASE
    live = read(optics / "result.json")
    play = read(optics / "mechanics.json")["reversal"]
    axes = live["transmission"]["shafts"]["axes"]
    spindles = {
        name: Shaft(Parameters(**row["parameters"])) for name, row in axes.items()
    }
    width = np.broadcast_to(play["full_width_arcmin"], (4,))[-1]
    half = math.radians(width / 120)
    datum = half * play["home_flank"][-1]
    shots = iter(live["motion_bursts"])
    errors = []
    with np.load(folder / "ticks.npz") as z:
        q = z["position_rad"][:, -1]
        w = z["shaft_work_j"]
    transferred = np.zeros(len(q))
    for op, h in zip(meta["operations"], play["history"], strict=True):
        if not op["phase"].startswith("turn "):
            continue
        name = op["phase"].split()[1]
        shaft = spindles[name]
        burst = next(shots)
        assert burst["knob"] == name
        observed = {s["wrist_sample"]: s for s in burst["observations"]}
        pos = math.radians(h["initial_output_deg"][-1])
        tick = op["first_tick"]
        index = 0
        for seg in h["segments"]:
            n = seg["samples"] - 1
            values = np.r_[
                math.radians(seg["initial_upstream_deg"][-1]), q[tick : tick + n]
            ]
            for i, angle in enumerate(values):
                pos = min(angle - datum + half, max(pos, angle - datum - half))
                if index:
                    old = shaft.input_work
                    shaft.step(math.radians(math.degrees(pos)))
                    # The duplicated boundary snapshot has zero physical duration in the arm integrator.
                    # Group any work at that snapshot with the first tick of the next segment.
                    transferred[tick + max(0, i - 1)] += shaft.input_work - old
                if index in observed:
                    shutter = observed[index]
                    np.testing.assert_allclose(
                        math.degrees(pos), shutter["wrist_deg"], atol=1e-8, rtol=0
                    )
                    delta = abs(math.degrees(shaft.dial) - shutter["dial_deg"])
                    errors.append(delta)
                index += 1
            tick += n
        assert tick == op["stop_tick"] and index == h["samples"]
    assert next(shots, None) is None and len(errors) == 8 * len(live["motion_bursts"])
    assert max(errors) < 1e-7
    totals = {}
    for name, shaft in spindles.items():
        totals[name] = dict()
        for key, value in shaft.summary().items():
            np.testing.assert_allclose(value, axes[name][key], atol=1e-7, rtol=1e-7)
            totals[name][key] = float(value)
    np.testing.assert_allclose(
        transferred.sum(),
        sum(x["input_work_j"] for x in totals.values()),
        rtol=0,
        atol=1e-10,
    )
    draw = w.sum(axis=1) + transferred
    study = report(draw, DT)
    study["sink_capacity_w_for_2200uf_52v"] = sink_requirement(draw, DT, 0.0022, 52)
    np.savez_compressed(folder / "spindle-work.npz", input_work_j=transferred)
    acceptance.save(
        folder / "spindles.json",
        dict(
            axes=totals,
            matched_shutters=len(errors),
            worst_dial_difference_deg=max(errors),
            total_input_work_j=float(transferred.sum()),
            shaft_loaded_lossless_bus=study,
            source_sha256=meta["traces_sha256"],
            spindle_trace_sha256=acceptance.digest(folder / "spindle-work.npz"),
        ),
    )


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    run(p.parse_args().folder)
