"""Exercise the calibrated synthetic installation and compare installed rod predictions with hidden stock."""

import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
import json

import numpy as np

from coupon_fit import OUT
from harness_elastic import elastic_span
from harness_sleeve import installed_sleeve
from motor_harness import (
    BASE,
    DEST,
    ROOT,
    STARTS,
    Layout,
    carrier_frames,
    json_at,
    points,
)

LAYOUT = "six-axis-360-ace-rack-f-coupon-sim.json"
EXTENDED = "six-axis-180-2link-ace-rack-f-coupon-sim.json"


async def loaded():
    from load_trial import loaded_motion
    from mcp_trial import run_arm

    fixture = Layout.read(BASE / LAYOUT)
    reference = json_at(DEST / "rack-f/loaded-trial.json")
    receipt = await run_arm(
        fixture,
        lambda session: loaded_motion(session, target=reference["target_deg"]),
        tool_force_n=reference["force_n"],
    )
    assert receipt["assembly"] == fixture.identity
    (OUT / "loaded-trial.json").write_text(json.dumps(receipt, indent=2) + "\n")


def compare(inputs):
    name, layout_name, q = inputs
    layout = Layout.read(BASE / layout_name)
    cfg = layout.harness
    frames = carrier_frames(layout, q, cfg["clocks"])
    truth = json_at(OUT / "benchmark.json")["grading"]
    rows = []
    for i, f in enumerate(frames):
        for k, s in enumerate(points(f, STARTS)):
            label = f"J{i + 1}-{('motor', 'feedback')[k]}"
            material = cfg["sleeves"]["by_lead"][label]
            actual = truth[material["specimen"]]
            end = np.array(cfg["anchors_mm"][i][k])
            length = cfg["lengths_mm"][i][k]
            # Identical segment mesh isolates inferred-vs-generating material error.
            pairs = []
            for ei, modulus in [
                (material["cable_ei_nmm2"], material["boot_modulus_mpa"]),
                (actual["true_ei_nmm2"], actual["true_modulus_mpa"]),
            ]:
                line, r = elastic_span(
                    s,
                    f[:3, 1],
                    end,
                    length,
                    k,
                    8,
                    ei,
                    modulus,
                    installed_sleeve(cfg, label),
                )
                pairs.append((line, r))
            (pred, p), (ref, t) = pairs
            moment = np.array(p["moment_on_clamp_nmm"]) - t["moment_on_clamp_nmm"]
            force = np.array(p["force_on_clamp_n"]) - t["force_on_clamp_n"]
            torque = np.zeros(6)
            for j, upstream in enumerate(frames[:i]):
                torque[j] = (
                    -upstream[:3, 2]
                    @ (np.cross(s - upstream[:3, 3], force) + moment)
                    / 1000
                )
            rows.append(
                dict(
                    lead=label,
                    max_centerline_error_mm=np.linalg.norm(pred - ref, axis=1).max(),
                    clamp_force_error_n=np.linalg.norm(force),
                    bend_error_mm=p["min_radius_mm"] - t["min_radius_mm"],
                    joint_holding_error_nm=torque.tolist(),
                )
            )
    return dict(
        station=name,
        assembly=layout.identity,
        joints_deg=q,
        leads=rows,
        system_holding_error_nm=np.sum(
            [r["joint_holding_error_nm"] for r in rows], axis=0
        ).tolist(),
    )


def transfer():
    moving = json_at(OUT / "loaded-trial.json")
    base = ROOT / "workcell/results/coupon-bench"
    center = json_at(base / "center-live/center.json")
    roll = json_at(base / "roll-live/roll.json")
    assert (
        center["assembly"] == moving["assembly"]
        and roll["assembly"] == Layout.read(BASE / EXTENDED).identity
    )
    assert all(
        json_at(base / p / "replay.json")["passed"]
        for p in ("center-live", "roll-live")
    )
    settled = next(
        c["observation"]["value"]
        for c in reversed(roll["calls"])
        if c["name"] == "index_camera" and c["state"] == "completed"
    )
    xy = next(
        c["operation"]["result"]
        for c in reversed(center["calls"])
        if c["name"] == "place_camera_xy" and c["operation"]["state"] == "completed"
    )
    stations = [
        ("home", LAYOUT, moving["start_deg"]),
        ("load", LAYOUT, moving["observed_deg"]),
        ("camera-dock", LAYOUT, center["dock_joints"]),
        ("camera-centered", LAYOUT, xy),
        ("camera-index", EXTENDED, settled),
    ]
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(compare, stations))
    stats = dict(
        max_centerline_error_mm=max(
            r["max_centerline_error_mm"] for s in rows for r in s["leads"]
        ),
        max_clamp_force_error_n=max(
            r["clamp_force_error_n"] for s in rows for r in s["leads"]
        ),
        max_joint_holding_error_nm=max(
            np.abs(s["system_holding_error_nm"]).max() for s in rows
        ),
        max_bend_error_mm=max(
            abs(r["bend_error_mm"]) for s in rows for r in s["leads"]
        ),
    )
    (OUT / "installed-transfer.json").write_text(
        json.dumps(dict(summary=stats, stations=rows), indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loaded", action="store_true")
    if parser.parse_args().loaded:
        asyncio.run(loaded())
    else:
        transfer()
