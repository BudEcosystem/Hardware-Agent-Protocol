"""Screen simultaneous powered stops from recorded simulation states against shared-link energy."""

import argparse
import csv
from math import ceil
from pathlib import Path

import mujoco
import numpy as np

from joint_mount_chd_shaft_work import (
    SOURCES,
    CASE,
    LAYOUT,
    CandidateLayout,
    candidate_scene,
    InclinedMount,
    DT,
    acceptance,
    read,
)
from joint_mount_chd_dc_bus import storage


def tool_points(d):
    tcp = d.site("tcp")
    return tcp.xpos + np.array([[0.025], [0.05]]) * tcp.xmat.reshape(3, 3)[:, 2]


def stop(model, d, q, v, rate):
    # The common stop time bounds each axis acceleration and preserves velocity direction ratios.
    duration = float(max(abs(v)) / np.radians(rate))
    n = max(1, ceil(duration / 0.002))
    dt = duration / n
    if dt == 0:
        raise ValueError("nonzero initial speed required")
    times = (np.arange(n) + 0.5) * dt
    accel = -v / duration
    w = np.empty((n, len(v)))
    d.qpos[:] = q
    d.qvel[:] = v
    mujoco.mj_forward(model, d)
    mujoco.mj_energyVel(model, d)
    start_ke = d.energy[1]
    p0 = -model.body_mass @ (d.xipos @ model.opt.gravity)
    initial_points = tool_points(d)
    drag = 0.0
    chords = []
    peak = 0.0
    for i, t in enumerate(times):
        d.qpos[:] = q + v * t + 0.5 * accel * t * t
        d.qvel[:] = v + accel * t
        d.qacc[:] = accel
        mujoco.mj_inverse(model, d)
        w[i] = d.qfrc_inverse * d.qvel * dt
        peak = max(peak, max(abs(d.qfrc_inverse)))
        drag += float(model.dof_damping @ np.square(d.qvel) * dt)
        end = (i + 1) * dt
        d.qpos[:] = q + v * end + 0.5 * accel * end * end
        mujoco.mj_kinematics(model, d)
        points = tool_points(d)
        chords.append(float(np.linalg.norm(points - initial_points, axis=1).max()))
        initial_points = points
    d.qvel[:] = 0
    mujoco.mj_forward(model, d)
    p1 = -model.body_mass @ (d.xipos @ model.opt.gravity)
    residual = float(w.sum() - (p1 - p0 - start_ke + drag))
    assert abs(residual) < 2e-5
    return w, 10 * np.asarray(chords), dt, float(start_ke), peak, residual


def run(folder):
    rec = read(folder / "work.json")
    src = SOURCES[rec["work_order"]] / CASE
    live = read(src / "result.json")
    assert rec["traces_sha256"] == acceptance.digest(folder / "ticks.npz")
    model = mujoco.MjModel.from_xml_string(
        candidate_scene(CandidateLayout.read(LAYOUT), live["station_angles_deg"])[0]
    )
    model.opt.gravity[:] = InclinedMount(2, 170).gravity
    data = mujoco.MjData(model)
    candidates = []
    best = {}
    max_res = 0.0
    with np.load(folder / "ticks.npz") as z, (folder / "simultaneous-stops.csv").open(
        "w", newline=""
    ) as f:
        q, v, w = [
            z[k] for k in ("position_rad", "speed_rad_s", "shaft_work_j")
        ]
        writer = csv.writer(f)
        writer.writerow(
            [
                "operation",
                "phase",
                "start tick",
                "deceleration deg/s2",
                "stop seconds",
                "initial kinetic J",
                "peak shaft torque Nm",
                "peak net return W",
                "peak storage J",
                "assisting 10 N peak storage J",
            ]
        )
        for op in rec["operations"]:
            a, b = op["first_tick"], op["stop_tick"]
            power = w[a:b].sum(axis=1) / DT
            ticks = sorted(
                set(
                    [
                        *range(a, b, 50),
                        a + int(power.argmin()),
                        a + int(power.argmax()),
                        a + int(np.linalg.norm(v[a:b], axis=1).argmax()),
                    ]
                )
            )
            for tick in ticks:
                if max(abs(v[tick])) < np.radians(0.1):
                    continue
                candidates.append(tick)
                for rate in (60, 120, 180):
                    wi, extra, dt, ke, peak, res = stop(
                        model, data, q[tick], v[tick], rate
                    )
                    max_res = max(max_res, abs(res))
                    draw = wi.sum(axis=1)
                    nom, assisting = storage(draw).max(), storage(draw - extra).max()
                    ret = max(0.0, float(-draw.min() / dt))
                    row = dict(
                        phase=op["phase"],
                        operation=op["operation"],
                        tick=tick,
                        rate_deg_s2=rate,
                        seconds=dt * len(wi),
                        initial_kinetic_j=ke,
                        nominal_peak_shaft_nm=peak,
                        peak_net_return_w=ret,
                        peak_storage_j=float(nom),
                        assisted_peak_storage_j=float(assisting),
                    )
                    writer.writerow(
                        list(
                            row[k]
                            for k in (
                                "operation",
                                "phase",
                                "tick",
                                "rate_deg_s2",
                                "seconds",
                                "initial_kinetic_j",
                                "nominal_peak_shaft_nm",
                                "peak_net_return_w",
                                "peak_storage_j",
                                "assisted_peak_storage_j",
                            )
                        )
                    )
                    for metric in (
                        "peak_net_return_w",
                        "peak_storage_j",
                        "assisted_peak_storage_j",
                        "nominal_peak_shaft_nm",
                    ):
                        if metric not in best or row[metric] > best[metric][metric]:
                            best[metric] = dict(
                                row,
                                initial_q_rad=q[tick].tolist(),
                                initial_v_rad_s=v[tick].tolist(),
                            )
    acceptance.save(
        folder / "stop-summary.json",
        dict(
            initial_states=len(candidates),
            modeled_stops=3 * len(candidates),
            rates_deg_s2=[60, 120, 180],
            max_abs_work_balance_error_j=max_res,
            worst=best,
            source_sha256=rec["traces_sha256"],
            cases_sha256=acceptance.digest(folder / "simultaneous-stops.csv"),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    run(p.parse_args().folder)
