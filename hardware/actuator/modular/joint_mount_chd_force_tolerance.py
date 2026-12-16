"""Stress the highest-reaction process direction with fit and orientation uncertainty."""

from concurrent.futures import ProcessPoolExecutor
import json
import numpy as np

from joint_mount_chd_force_direction import (
    DIRECTORY,
    DEST,
    inputs,
    screen_insertion,
    digest,
)
from joint_mount_chd_guide_tensor import matrix


def sample(job):
    k, rotation, force = job
    fits = json.loads((DEST / "synthetic-fits.json").read_text())["soft_tangent"][
        "fits"
    ]
    angle = np.deg2rad(rotation)
    rot = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    rows = []
    for op, q, state, _ in inputs(k):
        for install, fit in fits.items():
            for i, terms in enumerate(
                [fit["nominal_yz_mm_n"], *fit["vertices_yz_mm_n"]]
            ):
                tensor = rot @ matrix(terms) @ rot.T
                v = [tensor[0, 0], tensor[0, 1], tensor[1, 1]]
                rec = screen_insertion(
                    "focus", q, *state, guide_compliance=v, local_force_n=force
                )
                rows.append(
                    dict(
                        bearing_nm_rad=k,
                        rotation_deg=rotation,
                        installation=install,
                        fit="nominal" if i == 0 else f"vertex-{i-1}",
                        operation=op,
                        **rec,
                    )
                )
    return rows


if __name__ == "__main__":
    training = DIRECTORY / "bearing-screen.json"
    data = json.loads(training.read_text())
    baseline = data["lowest_passing_sampled_bearing_nm_rad"]
    critical = max(
        (r for r in data["cases"] if r["bearing_nm_rad"] == baseline),
        key=lambda r: r["peak_guide_radial_n"],
    )
    force = critical["force_n"]
    clock = json.loads((DEST / "orientation-sweep.json").read_text())[
        "best_sampled_rotation_deg"
    ]
    k_values = [k for k in (100000, 125000) if k >= baseline]
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = sum(
            pool.map(
                sample, [(k, clock + d, force) for k in k_values for d in (-5, 0, 5)]
            ),
            [],
        )
    from joint_mount_chd_force_envelope import score

    summary = {
        k: score([r for r in rows if r["bearing_nm_rad"] == k]) for k in k_values
    }
    report = dict(
        training_sha256=digest(training),
        selection_direction=critical["direction"],
        force_n=force,
        summary=summary,
        cases=rows,
    )
    (DIRECTORY / "fit-uncertainty.json").write_text(json.dumps(report, indent=2) + "\n")
    print(summary)
