"""Cross cable and sleeve stiffness independently and test mixed lead shapes for contact."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations, product
import json

import numpy as np
from scipy.spatial import cKDTree

from harness_elastic import elastic_span, inspect
from harness_sleeve import ORIGINAL, Sleeve, installed_sleeve
from motor_harness import BASE, DEST, STARTS, Layout, carrier_frames, json_at, points


def screen(case):
    layout = Layout.read(BASE / "six-axis-360-ace-rack-c.json")
    config = layout.harness
    q = json_at(DEST / "rack-c/installed-pose.json")["joints_deg"]
    frames = carrier_frames(layout, q, config["clocks"])
    values = []
    for axis, wire in ((4, 0), (5, 1), (4, 1), (3, 0)):
        frame = frames[axis]
        for modulus in (20, 2):
            _, row = elastic_span(
                points(frame, STARTS)[wire],
                frame[:3, 1],
                np.array(config["anchors_mm"][axis][wire]),
                config["lengths_mm"][axis][wire],
                wire,
                8,
                1000,
                modulus,
                case,
            )
            values.append(row["min_radius_mm"])
            if values[-1] < 103:
                break
        if values[-1] < 103:
            break
    return dict(
        section=case.section,
        evaluated_lead_cases=len(values),
        minimum_tested_radius_mm=min(values),
    )


def closest_independent_pair(branches, labels, settings):
    # Every material and cut choice for one lead is independent of the neighboring lead.
    # The closest points between the two unions give exactly the minimum over all pairs.
    union = []
    for shapes in branches:
        clouds, radii = zip(*shapes)
        assert len(set(radii)) == 1
        union.append(
            (cKDTree(np.vstack(clouds)), radii[0], np.cumsum([len(c) for c in clouds]))
        )
    nearest = float("inf")
    for i, j in combinations(range(len(branches)), 2):
        tree, ri, ends_i = union[i]
        other, rj, ends_j = union[j]
        lower = np.maximum(
            0, np.maximum(tree.mins - other.maxes, other.mins - tree.maxes)
        )
        deduction = ri + rj + 2
        if np.linalg.norm(lower) - deduction >= nearest:
            continue
        dist, neighbor = tree.query(other.data)
        index = int(dist.argmin())
        gap = float(dist[index] - deduction)
        if gap < nearest:
            nearest = gap
            first = settings[np.searchsorted(ends_i, neighbor[index], side="right")]
            second = settings[np.searchsorted(ends_j, index, side="right")]
            witness = dict(
                leads=[labels[k] for k in (i, j)],
                materials=[first[1:], second[1:]],
                cut_offsets_mm=[first[0], second[0]],
            )
    return nearest, witness


def station_trial(inputs):
    layout_name, name, q, mesh, trim = inputs
    layout = Layout.read(BASE / layout_name)
    cases = []
    branches = [[] for _ in range(12)]
    design = np.array(layout.harness["lengths_mm"])
    offsets = (0,)
    if trim:
        if layout.motor_harness == "motor-rack-D":
            design[1, 1], design[5, 1] = 548, 522
        offsets = (-2, 0, 2)
    settings = list(product(offsets, (1000, 5000, 20000), (2, 8, 20)))
    for cut_offset, ei, modulus in settings:
        row = inspect(
            layout,
            q,
            mesh,
            ei,
            modulus,
            lengths_mm=design + cut_offset,
            include_paths=True,
        )
        row["cut_offset_mm"] = cut_offset
        for i, (cloud, radius) in enumerate(row.pop("paths")):
            branches[i].append((cloud, radius))
        cases.append(row)
    nearest, witness = closest_independent_pair(
        branches, [v["lead"] for v in cases[0]["leads"]], settings
    )
    return dict(
        station=name,
        joints_deg=q,
        cases=cases,
        mixed_lead_gap_mm=nearest,
        mixed_witness=witness,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen", action="store_true")
    parser.add_argument("--rack", choices=("d", "e"), default="d")
    parser.add_argument(
        "--from-c",
        action="store_true",
        help="Use the archived C trajectory during design",
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--trim",
        action="store_true",
        help="Evaluate the proposed working lengths across independent ±2 mm cuts",
    )
    args = parser.parse_args()
    out = DEST / ("rack-" + args.rack)
    with ProcessPoolExecutor(args.workers) as pool:
        if args.screen:
            sections = [
                ORIGINAL,
                *(
                    Sleeve(*p)
                    for p in product(
                        (240, 270, 300, 330),
                        (0.22, 0.32, 0.42, 0.52),
                        (0.5, 0.75, 1.0),
                        (0.4, 0.55),
                    )
                ),
            ]
            report = list(pool.map(screen, sections))
            (out / "sleeve-screen.json").write_text(json.dumps(report, indent=2) + "\n")
            return
        if args.from_c:
            source = json_at(DEST / "rack-c/cut-trial.json")
            stations = {
                r["station"]: r["joints_deg"] for r in source["sampled_stations"]
            }
            trajectory_id = source["source_assembly"]
            filename = "prior-route-study.json"
        else:
            source = json_at(out / "installed-trial.json")
            stations = source["rod_stations_deg"]
            trajectory_id = source["assembly"]
            filename = "sleeve-validation.json"
        if args.trim:
            filename = (
                "prior-route-trim-study.json" if args.from_c else "trim-study.json"
            )
        name = f"six-axis-360-ace-rack-{args.rack}.json"
        if not args.from_c and trajectory_id != Layout.read(BASE / name).identity:
            raise ValueError("motion replay belongs to another registered installation")
        rows = list(
            pool.map(
                station_trial,
                [(name, label, q, 8, args.trim) for label, q in stations.items()],
            )
        )
    cases = [r for row in rows for r in row["cases"]]
    worst = min(cases, key=lambda r: r["min_bend_mm"])
    worst_lead = min(worst["leads"], key=lambda r: r["min_radius_mm"])["lead"]
    owner = next(row for row in rows if any(case is worst for case in row["cases"]))
    layout = Layout.read(BASE / name)
    config = layout.harness
    axis, branch = worst_lead.split("-")
    i = int(axis[1:]) - 1
    k = ("motor", "feedback").index(branch)
    frame = carrier_frames(layout, owner["joints_deg"], config["clocks"])[i]
    working_lengths = np.array(config["lengths_mm"])
    if args.trim and args.rack == "d":
        working_lengths[1, 1], working_lengths[5, 1] = 548, 522
    refined = []
    for mesh in (12, 8, 5, 4, 3, 2.5, 2) if args.trim else (12, 8, 5, 4):
        _, result = elastic_span(
            points(frame, STARTS)[k],
            frame[:3, 1],
            np.array(config["anchors_mm"][i][k]),
            working_lengths[i, k] + worst["cut_offset_mm"],
            k,
            mesh,
            worst["cable_ei_nmm2"],
            worst["boot_modulus_mpa"],
            installed_sleeve(config, worst_lead),
        )
        refined.append(dict(mesh_mm=mesh, **result))
    values = dict(
        min_bend_mm=worst["min_bend_mm"],
        min_refined_bend_mm=min(r["min_radius_mm"] for r in refined),
        min_drop_to_solid_mm=min(r["min_drop_to_solid_mm"] for r in cases),
        min_independent_pair_mm=min(row["mixed_lead_gap_mm"] for row in rows),
        max_support_n=max(r["max_support_n"] for r in cases),
        min_forward_mm=min(r["min_exit_forward_mm"] for r in cases),
    )
    checks = dict(
        bend=min(values["min_bend_mm"], values["min_refined_bend_mm"]) >= 100,
        clearance=values["min_drop_to_solid_mm"] >= 3,
        separation=values["min_independent_pair_mm"] >= 3,
        support=values["max_support_n"] <= 10,
        forward=values["min_forward_mm"] >= -1e-8,
    )
    report = dict(
        assembly=layout.identity,
        trajectory_assembly=trajectory_id,
        working_lengths_mm=working_lengths.tolist(),
        cut_offsets_mm=[-2, 0, 2] if args.trim else [0],
        extrema=values,
        checks=checks,
        passing=all(checks.values()),
        refinement=dict(
            lead=worst_lead,
            cut_offset_mm=worst["cut_offset_mm"],
            station=owner["station"],
            cable_ei_nmm2=worst["cable_ei_nmm2"],
            boot_modulus_mpa=worst["boot_modulus_mpa"],
            results=refined,
        ),
        stations=rows,
    )
    (out / filename).write_text(json.dumps(report, indent=2) + "\n")
    print(values, checks)


if __name__ == "__main__":
    main()
