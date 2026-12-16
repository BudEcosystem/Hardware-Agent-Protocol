"""Replay installed pickup kinematics with the measured CAD mass of four bench coupons."""

import argparse
from functools import cached_property
from pathlib import Path

import mujoco
import numpy as np

from joint_mount_brake_faults import BUILD, OUT, RUNS, cases, read, save
from joint_mount_reactions import CONTACT_Z
from joint_mount_retention_envelope import gravity_support
from kit import Layout
from twin import Twin, DT

COUPON = OUT / "coupon"


class CouponLayout(Layout):
    """Offline inertia study. Actual geometry requires its own commissioning."""

    @cached_property
    def mount_properties(self):
        mass = read(COUPON / "inertias.json")
        if self.joint_mount != mass["revision"]:
            raise ValueError("mismatched coupon inertia profile")
        return mass


def run(cache):
    layout = CouponLayout.read(COUPON / "layout.json")
    stock = Layout.read(BUILD / "layout.json")
    plant = Twin(layout)
    ref = Twin(stock)
    assert layout.identity != stock.identity
    delta = float(plant.model.body_mass.sum() - ref.model.body_mass.sum())
    np.testing.assert_allclose(
        delta, 4 * read(COUPON / "fit.json")["coupon_mass_delta_kg"], atol=1e-8
    )
    data = mujoco.MjData(plant.model)
    nominal = mujoco.MjData(ref.model)
    results = {}
    for label, names in RUNS.items():
        for case in names:
            _, _, motion, _, source = cases(label, case)
            key = f"{label}-{case}"
            with np.load(cache / (key + ".npz")) as archive:
                assert str(archive["source"]) == source and archive["dt"] == DT
                states = archive["states"].reshape(-1, 4, 4)
            assert len(states) == motion["source_ticks"]
            worst = 0.0
            peaks = np.zeros(4)
            tilted = np.zeros(4)
            for q, v, a, tau in states:
                for model, d in ((ref.model, nominal), (plant.model, data)):
                    d.qpos[:], d.qvel[:], d.qacc[:] = q, v, a
                    mujoco.mj_inverse(model, d)
                worst = max(worst, np.max(abs(nominal.qfrc_inverse - tau)))
                tcp = data.site("tcp")
                end = (
                    tcp.xpos
                    + np.asarray(CONTACT_Z)[:, None] * tcp.xmat.reshape(3, 3)[:, 2]
                )
                process = (
                    10
                    * np.linalg.norm(
                        np.cross(data.xaxis, end[:, None] - data.xanchor), axis=2
                    ).max(axis=0)
                    + motion["clutch_nm"]
                )
                peaks = np.maximum(peaks, abs(data.qfrc_inverse) + process)
                ids = plant.output_ids
                coeff = -plant.model.body_subtreemass[ids, None] * np.cross(
                    data.xaxis, data.subtree_com[ids] - data.xanchor
                )
                tilted = np.maximum(
                    tilted,
                    gravity_support(coeff, plant.model.opt.gravity, np.radians(5))
                    + process,
                )
            assert worst < 1e-5
            results[key] = dict(
                samples=len(states),
                stock_replay_error_nm=float(worst),
                loaded_motion_peak_nm=peaks.tolist(),
                five_degree_static_peak_nm=tilted.tolist(),
            )
    save(
        COUPON / "motion-loads.json",
        dict(
            installed_reference=stock.identity,
            coupon_mass_layout=layout.identity,
            added_mass_four_joints_kg=delta,
            episodes=results,
        ),
    )


def loaded_stops(label, case):
    from joint_mount_loaded_stop import LoadedPickup
    from rack_power import Supply, solve

    _, _, original, _, source = cases(label, case)
    layout = CouponLayout.read(COUPON / "layout.json")
    rows = []
    for m in original["moves"]:
        plant = LoadedPickup(layout, m["stops"]["controlled-240"]["adverse_load"])
        for accel in (160, 180):
            run = solve(
                plant,
                m["peak_q_deg"],
                m["peak_v_deg_s"],
                dict(
                    horizon_s=0.8,
                    retained_drive=dict(accel_deg_s2=accel, power_available_s=0.85),
                ),
                Supply(),
            )
            d = run["retained_drive"]
            b = run["electrical_reserve"]
            rows.append(
                dict(
                    operation=m["operation"],
                    accel_deg_s2=accel,
                    peak_motor_nm=max(d["peak_drive_torque_nm"]),
                    saturation_s=d["torque_saturation_s"],
                    outcome=d["release_reason"],
                    required_motor_j=b["required_motor_j"],
                    failure=b["first_failure"],
                    settled_from_s=run["settled_from_s"],
                )
            )
    save(
        COUPON / f"stops-{label}-{case}.json",
        dict(layout=layout.identity, episode=source, rows=rows),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path, nargs="?")
    p.add_argument("--stops", nargs=2, metavar=("INSTALLATION", "SPECIMEN"))
    a = p.parse_args()
    if a.stops:
        loaded_stops(*a.stops)
    elif a.cache:
        run(a.cache)
    else:
        p.error("supply a motion cache directory or --stops")
