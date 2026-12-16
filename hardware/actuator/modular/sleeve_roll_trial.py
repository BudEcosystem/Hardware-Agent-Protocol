"""Reintegrate the two-link optical index and inspect its actual intermediate and final poses."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
import json

import numpy as np

from harness_trial import replay_arm
from motor_harness import BASE, DEST, ROOT, Inspection, Layout, json_at
from sleeve_trial import station_trial


def main(rack="e"):
    name = f"six-axis-180-2link-ace-rack-{rack}.json"
    layout = Layout.read(BASE / name)
    cfg = layout.harness
    out = DEST / f"rack-{rack}/two-link"
    out.mkdir(exist_ok=True)
    evidence = ROOT / f"workcell/results/motor-harness/roll-live-{rack}"
    run = json_at(evidence / "roll.json")
    assert (
        json_at(evidence / "replay.json")["passed"]
        and run["assembly"] == layout.identity
    )
    calls = [
        c
        for c in run["calls"]
        if c["name"] == "index_camera" and c["state"] == "completed"
    ]
    assert calls
    inspector = Inspection(
        replace(layout, motor_harness=None),
        cfg["clocks"],
        np.array(cfg["anchors_mm"]),
        np.array(cfg["lengths_mm"]),
        np.zeros(3),
        True,
        cfg,
    )
    previous = np.zeros(6)
    stations = {"home": previous.tolist()}
    for ix, (twin, offset) in enumerate(
        replay_arm(layout, [c["operation"] for c in calls])
    ):
        path = np.array([previous, *twin.path[offset:]])
        arc = np.r_[0, np.linalg.norm(np.diff(path, axis=0), axis=1).cumsum()]
        stations[f"index-{ix + 1}-middle"] = path[
            np.searchsorted(arc, arc[-1] / 2)
        ].tolist()
        stations[f"index-{ix + 1}-settled"] = path[-1].tolist()
        previous = path[-1]
        np.testing.assert_allclose(
            previous, calls[ix]["observation"]["value"], atol=1e-8, rtol=0
        )
    for q in stations.values():
        inspector.sample(q)
    assert inspector.result()["all_pass"]
    (out / "installed-pose.json").write_text(
        json.dumps(inspector.scene, separators=(",", ":")) + "\n"
    )
    with ProcessPoolExecutor(3) as pool:
        rows = list(
            pool.map(
                station_trial, [(name, s, q, 8, False) for s, q in stations.items()]
            )
        )
    cases = [r for row in rows for r in row["cases"]]
    extrema = dict(
        min_bend_mm=min(r["min_bend_mm"] for r in cases),
        max_support_n=max(r["max_support_n"] for r in cases),
        min_drop_to_solid_mm=min(r["min_drop_to_solid_mm"] for r in cases),
        min_independent_pair_mm=min(row["mixed_lead_gap_mm"] for row in rows),
        min_exit_forward_mm=min(r["min_exit_forward_mm"] for r in cases),
    )
    passed = (
        extrema["min_bend_mm"] >= 100
        and extrema["max_support_n"] <= 10
        and extrema["min_drop_to_solid_mm"] >= 3
        and extrema["min_independent_pair_mm"] >= 3
        and extrema["min_exit_forward_mm"] >= -1e-8
    )
    report = dict(
        assembly=layout.identity,
        integrated_states=len(twin.path),
        sampled_joints_deg=stations,
        extrema=extrema,
        nominal_routing=inspector.result(),
        passing=passed,
        stations=rows,
    )
    (out / "installed-trial.json").write_text(json.dumps(report, indent=2) + "\n")
    print(passed, extrema)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rack", choices=("e", "f"), default="e")
    main(parser.parse_args().rack)
