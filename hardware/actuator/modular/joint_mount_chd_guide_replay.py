"""Sensitivity of the signed CHD insertion traces to fitted guide compliance tensors."""

from concurrent.futures import ProcessPoolExecutor
import json

import numpy as np

from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_guide_calibration import DEST
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_reversal_sweep import (
    FOLDER,
    RUN,
    TRACE,
    GuideLoads,
    insertion_state,
    screen_insertion,
)


def sample(case):
    fits = json.loads((DEST / "synthetic-fits.json").read_text())[case]["fits"]
    motion = json.loads((FOLDER / "dynamic-reactions.json").read_text())
    episode = json.loads((RUN / "result.json").read_text())
    assert motion["trace_sha256"] == digest(TRACE)
    assert motion["episode_sha256"] == digest(RUN / "result.json")
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    loads = GuideLoads(layout, episode["station_angles_deg"], [])
    loads.registration = BearingRegistration(layout, loads.mount, 60000)
    rows = []
    with np.load(TRACE) as src:
        history = src["q_rad"]
    for r in motion["records"]:
        if r["model"] != "recorded motion" or not r["phase"].startswith("insert "):
            continue
        name = r["phase"].split()[1]
        q = history[r["offset"] : r["offset"] + r["samples"]]
        state = insertion_state(layout, loads, name, q, 60000)
        models = [("reference", None)]
        if name == "focus":
            models = [
                (f"{install}/nominal", fit["nominal_yz_mm_n"])
                for install, fit in fits.items()
            ]
            models.extend(
                (f"{install}/vertex-{i}", v)
                for install, fit in fits.items()
                for i, v in enumerate(fit["vertices_yz_mm_n"])
            )
        for label, v in models:
            result = screen_insertion(name, q, *state, guide_compliance=v)
            rows.append(
                dict(
                    station=name,
                    operation=r["case"]["operation"],
                    model=label,
                    **result,
                )
            )
    return case, rows


if __name__ == "__main__":
    fits = DEST / "synthetic-fits.json"
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = dict(pool.map(sample, json.loads(fits.read_text())))
    (DEST / "insertion-results.json").write_text(
        json.dumps(
            dict(
                fit_sha256=digest(fits),
                trace_sha256=digest(TRACE),
                episode_sha256=digest(RUN / "result.json"),
                bearing_stiffness_nm_rad=60000,
                cases=results,
            ),
            indent=2,
        )
        + "\n"
    )
