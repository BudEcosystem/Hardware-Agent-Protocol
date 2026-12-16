"""Check an alternative J6 cut or the revised installed rack on a recorded optical trajectory."""

import argparse
from dataclasses import replace
from itertools import product
import json

import numpy as np

from harness_elastic import elastic_span, inspect
from harness_trial import replay_operations
from motor_harness import (
    BASE,
    DEST,
    ROOT,
    STARTS,
    Inspection,
    KG_M,
    guided_drop,
    Layout,
    carrier_frames,
    json_at,
    points,
)


def search_rack_plane():
    """Rank small rack-plane and length changes before the expensive full-motion checks."""
    layout = Layout.read(BASE / "six-axis-360-ace-rack.json")
    config = layout.harness
    origin = np.array(config["anchors_mm"][-1][0])
    q_final = json_at(DEST / "installed-pose.json")["joints_deg"]
    frames = [
        carrier_frames(layout, q, config["clocks"])[-1] for q in (np.zeros(6), q_final)
    ]
    candidates = []
    for dx, dz, length in product(
        (0, -25, 25, -50, 50), (0, -25, 25, -50, 50, -75), range(475, 626, 10)
    ):
        end = origin + [dx, 0, dz]
        try:
            radii = [
                guided_drop(points(f, STARTS)[0], f[:3, 1], end, length, KG_M[0])[
                    0
                ].min_radius_mm
                for f in frames
            ]
        except (RuntimeError, ValueError):
            continue
        if min(radii) > 113:
            cost = abs(length - config["lengths_mm"][-1][0]) + abs(dx) + abs(dz)
            candidates.append((cost, dx, dz, length, float(min(radii))))
    final_frame = frames[-1]
    scored = []
    for cost, dx, dz, length, radius in sorted(candidates)[:60]:
        try:
            _, rod = elastic_span(
                points(final_frame, STARTS)[0],
                final_frame[:3, 1],
                origin + [dx, 0, dz],
                length,
                0,
                12,
                1000,
                2,
            )
            soft_bend = rod["min_radius_mm"]
        except (RuntimeError, ValueError):
            soft_bend = None
        scored.append(
            dict(
                adjustment_sum_mm=cost,
                dx_mm=dx,
                dz_mm=dz,
                length_mm=length,
                prescribed_radius_mm=radius,
                centered_soft_radius_mm=soft_bend,
            )
        )
    result = dict(
        grid_cases=480, prescribed_radius_over_113_mm=len(candidates), scored=scored
    )
    (DEST / "rack-b/anchor-search.json").write_text(json.dumps(result, indent=2) + "\n")


def refine_critical_bends(layout, mixed_rows, out):
    worst = min(mixed_rows, key=lambda row: row["min_bend_mm"])
    pose = worst["joints_deg"]
    config = layout.harness
    frames = carrier_frames(layout, pose, config["clocks"])
    records = []
    for index, lead in enumerate(worst["leads"]):
        if lead["min_radius_mm"] >= 100:
            continue
        axis, wire = divmod(index, 2)
        frame = frames[axis]
        for mesh in (12, 8, 5):
            path, result = elastic_span(
                points(frame, STARTS)[wire],
                frame[:3, 1],
                np.array(config["anchors_mm"][axis][wire]),
                config["lengths_mm"][axis][wire],
                wire,
                mesh,
                worst["cable_ei_nmm2"],
                worst["boot_modulus_mpa"],
            )
            ds = result["segment_length_mm"]
            tangent = np.diff(path, axis=0) / ds
            joint = 1 + np.argmax(np.linalg.norm(np.diff(tangent, axis=0), axis=1))
            records.append(
                dict(
                    lead=lead["lead"],
                    mesh_mm=mesh,
                    bend_radius_mm=result["min_radius_mm"],
                    location_mm=joint * ds,
                )
            )
    details = dict(
        cable_ei_nmm2=worst["cable_ei_nmm2"],
        boot_modulus_mpa=worst["boot_modulus_mpa"],
        assembly=layout.identity,
        station=worst["station"],
        joints_deg=pose,
        rows=records,
    )
    (out / "critical-bends.json").write_text(json.dumps(details, indent=2) + "\n")


def main(rack="a"):
    suffix = "" if rack == "a" else f"-{rack}"
    name = "six-axis-360-ace-rack" + suffix
    live_dir = "zeiss-live" + suffix
    layout = Layout.read(BASE / (name + ".json"))
    live = json_at(ROOT / "workcell/results/motor-harness" / live_dir / "center.json")
    out = DEST if rack == "a" else DEST / f"rack-{rack}"
    assert layout.identity == live["assembly"]
    config = layout.harness
    stations = [("home", np.zeros(6))]
    for operation, (twin, offset) in enumerate(replay_operations(layout, live)):
        path = np.array([stations[-1][1], *twin.path[offset:]])
        travel = np.r_[0, np.linalg.norm(np.diff(path, axis=0), axis=1).cumsum()]
        for fraction in (0.25, 0.5, 0.75, 1):
            i = np.searchsorted(travel, fraction * travel[-1])
            stations.append((f"operation-{operation + 1}-{fraction:.2f}", path[i]))

    lengths = np.array(config["lengths_mm"])
    cuts = []
    for name, q in (stations[0], stations[-1]):
        frame = carrier_frames(layout, q, config["clocks"])[-1]
        test_lengths = (
            tuple(config["lengths_mm"][-1][0] + delta for delta in (-5, 0, 5))
            if rack != "a"
            else (530, 540, 550, 560, 570, 575, 580, 590, 600)
        )
        material_pairs = (
            list(product((1000, 5000, 20000), (2, 8, 20)))
            if rack == "c"
            else [(1000, 2)]
        )
        for length, (cable_ei, modulus) in product(test_lengths, material_pairs):
            start = points(frame, STARTS)[0]
            axis = frame[:3, 1]
            end = np.array(config["anchors_mm"][-1][0])
            _, row = elastic_span(start, axis, end, length, 0, 8, cable_ei, modulus)
            cuts.append(
                dict(
                    station=name,
                    j6_motor_mm=length,
                    cable_ei_nmm2=cable_ei,
                    boot_modulus_mpa=modulus,
                    **row,
                )
            )

    if rack == "a":
        lengths[-1, 0] = 575
    prescribed = Inspection(
        replace(layout, motor_harness=None),
        config["clocks"],
        np.array(config["anchors_mm"]),
        lengths,
        np.zeros(3),
        True,
    )
    rows = []
    cross_rows = []
    paired = [(1000, 2), (5000, 8), (20000, 20)]
    for name, q in stations:
        prescribed.sample(q)
        endpoints = (stations[0][0], stations[-1][0])
        material_pairs = (
            product((1000, 5000, 20000), (2, 8, 20))
            if rack == "c" and name in endpoints
            else paired
        )
        for cable_ei, sleeve_modulus in material_pairs:
            row = inspect(layout, q, 8, cable_ei, sleeve_modulus, lengths)
            row["station"] = name
            row["joints_deg"] = q.tolist()
            row["checks"] = dict(
                bend=row["min_bend_mm"] >= 100,
                support=row["max_support_n"] <= 10,
                solids=row["min_drop_to_solid_mm"] >= 3,
                separation=row["min_drop_to_drop_mm"] >= 3,
                exits_outward=row["min_exit_forward_mm"] >= -1e-8,
            )
            if (cable_ei, sleeve_modulus) in paired:
                rows.append(row)
            else:
                cross_rows.append(row)
        print(name, "completed", flush=True)
    report = dict(
        source_assembly=layout.identity,
        j6_motor_trial_mm=lengths[-1, 0],
        cuts=cuts,
        sampled_stations=rows,
        elastic_passing=all(all(r["checks"].values()) for r in rows),
        prescribed=prescribed.result(),
        passing=prescribed.result()["all_pass"]
        and all(all(r["checks"].values()) for r in rows),
    )
    if cross_rows:
        refine_critical_bends(layout, cross_rows, out)
        report["mixed_endpoint_stations"] = cross_rows
        report["mixed_endpoints_passing"] = all(
            all(r["checks"].values()) for r in cross_rows
        )
        report["paired_path_passing"] = report["passing"]
        report["passing"] = report["passing"] and report["mixed_endpoints_passing"]
    (out / "cut-trial.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rack", choices=("a", "b", "c"), default="a")
    parser.add_argument("--search", action="store_true")
    args = parser.parse_args()
    if args.search:
        search_rack_plane()
    else:
        main(args.rack)
