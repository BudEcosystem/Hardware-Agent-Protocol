"""Compare equivalent bearing principal-axis clockings at fixed primitive geometry."""

from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import product

import numpy as np

from joint_mount_chd_force_envelope import directions, blind_directions, sample, score
from joint_mount_chd_force_live import parameters
from joint_mount_chd_layout import digest
from joint_mount_chd_tilt_bench import OUT, write_json
from joint_mount_chd_tilt_transfer import repeat_profiles


def stiffness(bits):
    base = dict(repeat_profiles())["weak-diagonal nominal all four"]
    quarter = np.array([[0.0, -1.0], [1.0, 0.0]])
    for i, turn in enumerate(bits):
        if turn:
            base[i] = quarter @ base[i] @ quarter.T
    return base.tolist()


def run_set(jobs):
    guide, _, _ = parameters()
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = sum(pool.map(partial(sample, override=guide), jobs), [])
    return rows


def rank(stats):
    return (-stats["passed"], stats["max_radial_n"], stats["max_lateral_mm"])


def run():
    training = list(directions())
    keys = list(product((0, 1), repeat=4))
    jobs = [(stiffness(key), "".join(map(str, key)), training, (10,)) for key in keys]
    rows = run_set(jobs)
    stats = {
        name: score([r for r in rows if r["group"] == name]) for _, name, _, _ in jobs
    }
    assert all(r["cases"] == 100 and r["unresolved"] == 0 for r in stats.values())
    ordered = sorted(stats, key=lambda group: rank(stats[group]))
    selected = list(dict.fromkeys([ordered[0], ordered[-1], "0000"]))
    blind = list(blind_directions())
    holdout = run_set(
        [
            (stiffness(tuple(map(int, name))), name, blind[i::3], (10,))
            for name in selected
            for i in range(3)
        ]
    )
    summary = {
        name: score([r for r in holdout if r["group"] == name]) for name in selected
    }
    assert all(r["cases"] == 128 and r["unresolved"] == 0 for r in summary.values())
    # Keep per-case geometry and force evidence without repeating the unchanged tensor.
    for row in rows + holdout:
        row.pop("bearing_nm_rad")
    write_json(
        OUT / "clock-screen.json",
        dict(
            worksheet_campaign_sha256=digest(OUT / "synthetic-validation.json"),
            setting_housing_stiffness_nm_rad={n: k for k, n, _, _ in jobs},
            training=stats,
            selected_best=ordered[0],
            selected_worst=ordered[-1],
            holdout=summary,
            cases=rows + holdout,
        ),
    )
    print(ordered[0], ordered[-1], summary, flush=True)


if __name__ == "__main__":
    run()
