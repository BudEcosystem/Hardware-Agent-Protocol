"""Select compatible static cuts from the archived 383-option shortlist."""

import csv
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from itertools import combinations, product
import json

import mujoco
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix
from scipy.spatial import cKDTree

from harness_elastic import elastic_span
from harness_sleeve import ORIGINAL, LONG
from motor_harness import (
    BASE,
    DEST,
    RADII,
    STARTS,
    Layout,
    carrier_frames,
    fixture_model,
    geom_gap,
    json_at,
    points,
)
from twin import Twin

OUT = DEST / "loaded-route"
LAYOUT = Layout.read(BASE / "six-axis-360-ace.json")
BASELINE = json_at(OUT / "baseline.json")
CONFIG = json_at(DEST / "rack-e/installation.json")
TARGET = np.array(BASELINE["target_deg"])
STATIONS = (
    np.zeros(6),
    TARGET,
    json_at(DEST / "rack-e/installed-pose.json")["joints_deg"],
    TARGET * 0.5,
    TARGET * 0.25,
    TARGET * 0.75,
)


@lru_cache(maxsize=12)
def geometry(clocks):
    model, pairs = fixture_model(LAYOUT, clocks)
    states, frames = [], []
    for q in STATIONS:
        state = mujoco.MjData(model)
        state.qpos[:] = np.radians(q)
        mujoco.mj_forward(model, state)
        frames.append(carrier_frames(LAYOUT, q, clocks))
        states.append(state)
    return model, pairs, states, frames


def grade(row):
    i, k = int(row["axis"]) - 1, int(row["branch"] == "feedback")
    clock, length = int(row["clock_quarters"]), float(row["cut_mm"])
    anchor = np.array([float(row[f"{a}_mm"]) for a in "xyz"])
    model, _, states, poses = geometry((clock,) * 6)
    sleeve = LONG if int(row["sleeve_mm"]) == 240 else ORIGINAL
    effort, clouds, radii, pulls = [], [], [], []
    for state, frames in zip(states, poses):
        f = frames[i]
        start = points(f, STARTS)[k]
        line, rod = elastic_span(
            start, f[:3, 1], anchor, length, k, 22, 5000, 8, sleeve, fast=True
        )
        n = int(np.ceil(rod["segment_length_mm"] / 5))
        cloud = np.vstack(
            [
                (
                    line[:-1, None]
                    + np.arange(n)[None, :, None] / n * np.diff(line, axis=0)[:, None]
                ).reshape(-1, 3),
                line[-1],
            ]
        )
        if (
            rod["min_radius_mm"] < 105
            or rod["max_support_n"] > 9
            or ((cloud - start) @ f[:3, 1]).min() < -0.001
            or any(
                geom_gap(model, state, g, cloud).min() < RADII[k] + 8.5
                for g in range(model.ngeom)
                if not model.geom(g).name.startswith("H")
            )
        ):
            return None
        axes = np.array([p[:3, 2] for p in frames[:i]]).reshape(-1, 3)
        origins = np.array([p[:3, 3] for p in frames[:i]]).reshape(-1, 3)

        def torque(position, force):
            return -np.sum(np.cross((position - origins) / 1000, force) * axes, axis=1)

        demand = np.zeros(6)
        demand[:i] = (
            torque(start, rod["force_on_clamp_n"])
            - axes @ np.array(rod["moment_on_clamp_nmm"]) / 1000
        )
        if k == 0:
            for mass, center in [
                (
                    CONFIG["carrier"]["mass_kg"],
                    1000 * np.array(CONFIG["carrier"]["center_m"]),
                ),
                (CONFIG["connector_kg"], CONFIG["connector_center_mm"]),
                (CONFIG["stowed_kg"], CONFIG["stowed_center_mm"]),
            ]:
                demand[:i] += torque(points(f, np.array(center)), [0, 0, -mass * 9.81])
        effort.append(demand)
        radii.append(rod["min_radius_mm"])
        pulls.append(rod["max_support_n"])
        clouds.append(cloud.astype("float32"))
    return dict(
        row=row,
        axis=i,
        wire=k,
        clock=clock,
        clouds=clouds,
        effort=np.array(effort),
        cost=length / 1500 + 300 / min(radii) + 0.14 * max(pulls),
    )


def select(options):
    def indices(i, k, clock=None):
        return [
            j
            for j, r in enumerate(options)
            if (r["axis"], r["wire"]) == (i, k)
            and (clock is None or r["clock"] == clock)
        ]

    rules = {}

    def add(coeff, low, high):
        rules[(tuple(sorted(coeff.items())), low, high)] = None

    for i, k in product(range(6), range(2)):
        add(dict.fromkeys(indices(i, k), 1), 1, 1)
    for i, clock in product(range(6), range(4)):
        add(
            dict.fromkeys(indices(i, 0, clock), 1)
            | dict.fromkeys(indices(i, 1, clock), -1),
            0,
            0,
        )
    loaded, bare = Twin(LAYOUT, tool_force_n=BASELINE["force_world_n"]), Twin(LAYOUT)
    for station, q in enumerate(STATIONS):
        twin = bare if station == 2 else loaded
        state = twin.state(q)
        bias = state.qfrc_bias - (twin.applied_tool_torque(state) if twin.loaded else 0)
        for axis in range(6):
            add(
                {j: r["effort"][station, axis] for j, r in enumerate(options)},
                -13.5 - bias[axis],
                13.5 - bias[axis],
            )

    it = 0
    while True:
        rows, cols, values, lo, hi = [], [], [], [], []
        for n, (terms, lower, upper) in enumerate(rules):
            lo.append(lower)
            hi.append(upper)
            for col, value in terms:
                rows.append(n)
                cols.append(col)
                values.append(value)
        matrix = coo_matrix(
            (values, (rows, cols)), shape=(len(rules), len(options))
        ).tocsr()
        result = milp(
            [r["cost"] for r in options],
            integrality=np.ones(len(options)),
            bounds=Bounds(0, 1),
            constraints=LinearConstraint(matrix, lo, hi),
        )
        if not result.success:
            raise RuntimeError(result.message)
        chosen = np.flatnonzero(result.x > 0.5)
        clocks = tuple(
            next(options[j]["clock"] for j in chosen if options[j]["axis"] == i)
            for i in range(6)
        )
        model, pairs, states, _ = geometry(clocks)
        count = len(rules)
        for a, b in pairs:
            if (
                min(
                    1000 * mujoco.mj_geomDistance(model, d, a, b, 0.1, None)
                    for d in states
                )
                < 4
            ):
                axes = [
                    int(n[1])
                    for n in (model.geom(a).name, model.geom(b).name)
                    if n.startswith("H")
                ]
                add(
                    {j: 1 for i in axes for j in indices(i, 0, clocks[i])},
                    0,
                    len(axes) - 1,
                )
        for j in chosen:
            r = options[j]
            for g in range(model.ngeom):
                name = model.geom(g).name
                if name.startswith("H") and int(name[1]) != r["axis"]:
                    if (
                        min(
                            geom_gap(model, d, g, p).min()
                            for d, p in zip(states, r["clouds"])
                        )
                        < RADII[r["wire"]] + 10.5
                    ):
                        axis = int(name[1])
                        add(
                            {j: 1} | dict.fromkeys(indices(axis, 0, clocks[axis]), 1),
                            0,
                            1,
                        )
        for a, b in combinations(chosen, 2):
            r, s = options[a], options[b]
            cutoff = RADII[r["wire"]] + RADII[s["wire"]] + 16
            if any(
                cKDTree(p).query(q)[0].min() < cutoff
                for p, q in zip(r["clouds"], s["clouds"])
            ):
                add({a: 1, b: 1}, 0, 1)
        if len(rules) == count:
            return dict(
                shortlist_size=len(options),
                iterations=it + 1,
                selected=[options[j]["row"] for j in chosen],
            )
        it += 1


if __name__ == "__main__":
    with (OUT / "candidate-cuts.csv").open() as f, ProcessPoolExecutor(6) as pool:
        options = [r for r in pool.map(grade, csv.DictReader(f)) if r is not None]
    (OUT / "selection.json").write_text(json.dumps(select(options), indent=2) + "\n")
