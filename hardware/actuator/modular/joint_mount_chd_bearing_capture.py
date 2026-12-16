"""Screen five recorded insertions at a range of installed bearing tilt stiffnesses."""

import json

import numpy as np

from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_foundation_dynamics import GuideLoads
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_reversal_sweep import FOLDER, RUN, TRACE, insertion


def run():
    motion = json.loads((FOLDER / "dynamic-reactions.json").read_text())
    episode = json.loads((RUN / "result.json").read_text())
    assert motion["trace_sha256"] == digest(TRACE) and motion[
        "episode_sha256"
    ] == digest(RUN / "result.json")
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    loads = GuideLoads(layout, episode["station_angles_deg"], [])
    rows = [
        r
        for r in motion["records"]
        if r["model"] == "recorded motion" and r["phase"].startswith("insert ")
    ]
    baseline = json.loads((OUT / "simulation/13000/reversal/sweep.json").read_text())[
        "groups"
    ][0]
    with np.load(TRACE) as series:
        q = series["q_rad"]
    trials = []
    configs = [
        (k, 100) for k in [None, 30000, 45000, 60000, 75000, 100000, 150000, 300000]
    ]
    configs.extend((k, g) for k in (30000, 60000) for g in (150, 200))
    for k, guide in configs:
        if k is not None:
            loads.registration = BearingRegistration(layout, loads.mount, k)
        results = []
        for r, old in zip(rows, baseline["cases"], strict=True):
            n = r["phase"].split()[1]
            batch = q[r["offset"] : r["offset"] + r["samples"]]
            record = insertion(
                layout,
                loads,
                n,
                batch,
                bearing_stiffness=k,
                guide_stiffness=guide if n == "focus" else 100,
            )
            assert old["knob"] == n
            if k is None:
                for field in ("inlet_margin_mm", "max_lateral_mm", "max_tilt_deg"):
                    assert abs(record[field] - old[field]) < 1e-8
            results.append(dict(station=n, operation=r["case"]["operation"], **record))
        trials.append(
            dict(
                bearing_nm_rad=k if k is not None else 100000,
                self_weight_tilt=k is not None,
                focus_guide_stiffness_n_mm=guide,
                insertions=results,
                passing=sum(
                    bool(r["capture_pass"] and r["radial_and_tilt_pass"])
                    for r in results
                ),
            )
        )
    (OUT / "bearing-loads/insertion-sweep.json").write_text(
        json.dumps(dict(trace_sha256=motion["trace_sha256"], cases=trials), indent=2)
        + "\n"
    )


if __name__ == "__main__":
    run()
