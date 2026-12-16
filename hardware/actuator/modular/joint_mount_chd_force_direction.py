"""Screen radial process-force magnitude and direction on both signed focus insertions."""

from concurrent.futures import ProcessPoolExecutor
import json

import numpy as np

from joint_mount_chd_guide_calibration import DEST
from joint_mount_chd_guide_replay import (
    BearingRegistration,
    CandidateLayout,
    FOLDER,
    GuideLoads,
    OUT,
    RUN,
    TRACE,
    digest,
    insertion_state,
    screen_insertion,
)

DIRECTORY = DEST.parent / "force-direction"


def inputs(bearing=60000):
    motion = json.loads((FOLDER / "dynamic-reactions.json").read_text())
    live = json.loads((RUN / "result.json").read_text())
    assert motion["trace_sha256"] == digest(TRACE) and motion[
        "episode_sha256"
    ] == digest(RUN / "result.json")
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    loads = GuideLoads(layout, live["station_angles_deg"], [])
    loads.registration = BearingRegistration(layout, loads.mount, bearing)
    clock = json.loads((DEST / "orientation-sweep.json").read_text())
    best = next(
        r
        for r in clock["samples"]
        if r["rotation_deg"] == clock["best_sampled_rotation_deg"]
    )
    with np.load(TRACE) as f:
        history = f["q_rad"]
    for r in motion["records"]:
        if r["model"] == "recorded motion" and r["phase"] == "insert focus":
            q = history[r["offset"] : r["offset"] + r["samples"]]
            yield r["case"]["operation"], q, insertion_state(
                layout, loads, "focus", q, bearing
            ), best["compliance_yz_mm_n"]


def forces(degrees):
    rows = []
    for op, q, state, terms in inputs():
        for deg in degrees:
            a = np.radians(deg)
            for magnitude in ((0, 2.5, 5, 7.5, 10) if deg == 0 else (2.5, 5, 7.5, 10)):
                f = [0, magnitude * np.cos(a), magnitude * np.sin(a)]
                r = screen_insertion(
                    "focus", q, *state, guide_compliance=terms, local_force_n=f
                )
                rows.append(
                    dict(
                        operation=op,
                        force_n=f,
                        magnitude_n=magnitude,
                        azimuth_deg=deg,
                        **r
                    )
                )
    return rows


if __name__ == "__main__":
    DIRECTORY.mkdir(exist_ok=True)
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = sum(
            pool.map(forces, [range(i, 360, 60) for i in (0, 15, 30, 45)]), []
        )
    (DIRECTORY / "transverse-sweep.json").write_text(
        json.dumps(
            dict(
                selection_sha256=digest(DEST / "orientation-sweep.json"),
                trace_sha256=digest(TRACE),
                episode_sha256=digest(RUN / "result.json"),
                cases=results,
            ),
            indent=2,
        )
        + "\n"
    )
