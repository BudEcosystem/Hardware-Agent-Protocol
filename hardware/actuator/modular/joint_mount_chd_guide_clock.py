"""Rotate a fitted effective guide response in the station plane on the recorded approach."""

from concurrent.futures import ProcessPoolExecutor
import argparse
import json
from functools import partial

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
from joint_mount_chd_guide_tensor import matrix


def angles(degrees, *, validate=False):
    motion = json.loads((FOLDER / "dynamic-reactions.json").read_text())
    live = json.loads((RUN / "result.json").read_text())
    assert motion["trace_sha256"] == digest(TRACE) and motion[
        "episode_sha256"
    ] == digest(RUN / "result.json")
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    loads = GuideLoads(layout, live["station_angles_deg"], [])
    loads.registration = BearingRegistration(layout, loads.mount, 60000)
    fits = json.loads((DEST / "synthetic-fits.json").read_text())["soft_tangent"][
        "fits"
    ]
    models = [("1/nominal", fits["1"]["nominal_yz_mm_n"])]
    if validate:
        models += [("2/nominal", fits["2"]["nominal_yz_mm_n"])]
        models.extend(
            (f"{install}/vertex-{i}", v)
            for install, fit in fits.items()
            for i, v in enumerate(fit["vertices_yz_mm_n"])
        )
    rows = []
    with np.load(TRACE) as src:
        full = src["q_rad"]
    for r in motion["records"]:
        if r["model"] != "recorded motion" or r["phase"] != "insert focus":
            continue
        q = full[r["offset"] : r["offset"] + r["samples"]]
        state = insertion_state(layout, loads, "focus", q, 60000)
        for deg in degrees:
            a = np.radians(deg)
            rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
            for label, terms in models:
                new = rot @ matrix(terms) @ rot.T
                terms = new[0, 0], new[0, 1], new[1, 1]
                result = screen_insertion("focus", q, *state, guide_compliance=terms)
                rows.append(
                    dict(
                        rotation_deg=deg,
                        operation=r["case"]["operation"],
                        fit=label,
                        compliance_yz_mm_n=terms,
                        **result,
                    )
                )
    return rows


def select():
    with ProcessPoolExecutor(max_workers=4) as pool:
        rows = sum(
            pool.map(angles, [list(range(i, 180, 20)) for i in (0, 5, 10, 15)]), []
        )
    scored = []
    for deg in range(0, 180, 5):
        pair = [r for r in rows if r["rotation_deg"] == deg]
        if len(pair) != 2 or any(not r.get("radial_and_tilt_pass") for r in pair):
            continue
        if max(r["peak_guide_radial_n"] for r in pair) <= 20:
            scored.append((max(r["max_lateral_mm"] for r in pair), deg))
    best = min(scored) if scored else None
    (DEST / "orientation-sweep.json").write_text(
        json.dumps(
            dict(
                fits_sha256=digest(DEST / "synthetic-fits.json"),
                trace_sha256=digest(TRACE),
                best_sampled_rotation_deg=best[1] if best else None,
                admissible_rotations_deg=sorted(deg for _, deg in scored),
                samples=rows,
            ),
            indent=2,
        )
        + "\n"
    )


def validate_selection():
    path = DEST / "orientation-sweep.json"
    best = json.loads(path.read_text())["best_sampled_rotation_deg"]
    if best is None:
        raise ValueError("no orientation met the selection limits")
    with ProcessPoolExecutor(max_workers=3) as pool:
        rows = sum(
            pool.map(
                partial(angles, validate=True), [[(best + d) % 180] for d in (-5, 0, 5)]
            ),
            [],
        )
    (DEST / "orientation-validation.json").write_text(
        json.dumps(dict(selection_sha256=digest(path), samples=rows), indent=2) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--verify-selected", action="store_true")
    if p.parse_args().verify_selected:
        validate_selection()
    else:
        select()
