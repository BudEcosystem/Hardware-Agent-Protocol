"""Refine each outlet's limiting E pose and export a bench setup for measured cable coupons."""

import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import product

import numpy as np

from harness_elastic import elastic_span
from harness_sleeve import installed_sleeve
from motor_harness import BASE, DEST, STARTS, Layout, carrier_frames, json_at, points

OUT = DEST / "rack-e"


def refine(inputs):
    index, witness = inputs
    layout = Layout.read(BASE / "six-axis-360-ace-rack-e.json")
    cfg = layout.harness
    i, k = divmod(index, 2)
    label = f"J{i + 1}-{('motor', 'feedback')[k]}"
    frame = carrier_frames(layout, witness["q"], cfg["clocks"])[i]
    outlet = points(frame, STARTS)[k]
    anchor = np.array(cfg["anchors_mm"][i][k])
    length = cfg["lengths_mm"][i][k] + witness["offset"]
    spec = installed_sleeve(cfg, label)
    rows = []
    meshes = [4, 2.5, 2] if witness["radius_mm"] < 112 else [4]
    for mesh in meshes:
        path, r = elastic_span(
            outlet,
            frame[:3, 1],
            anchor,
            length,
            k,
            mesh,
            witness["ei"],
            witness["modulus"],
            spec,
        )
        ds = r["segment_length_mm"]
        tangents = np.diff(path, axis=0) / ds
        site = 1 + np.argmax(np.linalg.norm(np.diff(tangents, axis=0), axis=1))
        rows.append(
            dict(
                mesh_mm=mesh,
                radius_mm=r["min_radius_mm"],
                position_from_exit_mm=site * ds,
                force_on_clamp_n=r["force_on_clamp_n"],
                moment_on_clamp_nmm=r["moment_on_clamp_nmm"],
                max_support_n=r["max_support_n"],
                stationarity_residual_nmm=r["stationarity_residual_nmm"],
            )
        )
    return dict(
        lead=label,
        section=spec.section,
        length_mm=length,
        anchor_from_outlet_mm=(anchor - outlet).tolist(),
        outlet_axis=frame[:3, 1].tolist(),
        stator_x=frame[:3, 0].tolist(),
        witness=witness,
        refinements=rows,
    )


def lip_case(inputs):
    lead, w, cut, mesh = inputs
    layout = Layout.read(BASE / "six-axis-360-ace-rack-e.json")
    cfg = layout.harness
    axis, branch = lead.split("-")
    i, k = int(axis[1:]) - 1, ("motor", "feedback").index(branch)
    f = carrier_frames(layout, w["q"], cfg["clocks"])[i]
    _, row = elastic_span(
        points(f, STARTS)[k],
        f[:3, 1],
        np.array(cfg["anchors_mm"][i][k]),
        cut,
        k,
        mesh,
        w["ei"],
        w["modulus"],
        installed_sleeve(cfg, lead),
    )
    return dict(
        cut_mm=cut,
        mesh_mm=mesh,
        radius_mm=row["min_radius_mm"],
        reaction_n=row["max_support_n"],
    )


def inspect_lip():
    source = json_at(OUT / "lead-refinement.json")
    limit = min(
        source["leads"],
        key=lambda lead: min(r["radius_mm"] for r in lead["refinements"]),
    )
    nominal = limit["length_mm"] - limit["witness"]["offset"]
    with ProcessPoolExecutor(3) as pool:
        rows = list(
            pool.map(
                lip_case,
                [
                    (limit["lead"], limit["witness"], nominal + offset, mesh)
                    for offset, mesh in product(range(-2, 3), (3, 2, 1.5))
                ],
            )
        )
    report = dict(
        assembly=source["assembly"],
        lead=limit["lead"],
        witness=limit["witness"],
        trials=rows,
    )
    (OUT / "lip-refinement.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    source = json_at(OUT / "trim-study.json")
    installed = Layout.read(BASE / "six-axis-360-ace-rack-e.json")
    if (
        source["assembly"] != installed.identity
        or source["trajectory_assembly"] != installed.identity
        or not np.array_equal(
            source["working_lengths_mm"], installed.harness["lengths_mm"]
        )
    ):
        raise ValueError(
            "coupon setup requires the E trajectory and its registered working lengths"
        )
    selected = {}
    for station in source["stations"]:
        for material in station["cases"]:
            for i, lead in enumerate(material["leads"]):
                r = lead["min_radius_mm"]
                if i not in selected or r < selected[i]["radius_mm"]:
                    selected[i] = dict(
                        station=station["station"],
                        q=station["joints_deg"],
                        radius_mm=r,
                        offset=material["cut_offset_mm"],
                        ei=material["cable_ei_nmm2"],
                        modulus=material["boot_modulus_mpa"],
                    )
    with ProcessPoolExecutor(3) as pool:
        rows = list(pool.map(refine, sorted(selected.items())))
    minimum = min(r["radius_mm"] for row in rows for r in row["refinements"])
    max_force = max(r["max_support_n"] for row in rows for r in row["refinements"])
    result = dict(
        assembly=source["assembly"],
        sampled_pose_and_cut_checks=source["checks"],
        min_refined_radius_mm=minimum,
        max_refined_support_n=max_force,
        passing=source["passing"] and minimum >= 100 and max_force <= 10,
        leads=rows,
    )
    (OUT / "lead-refinement.json").write_text(json.dumps(result, indent=2) + "\n")
    with (OUT / "coupon-setups.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Lead",
                "Station",
                "Free length mm",
                "Cable EI N mm2",
                "Sleeve modulus MPa",
                *[f"Rack anchor relative to outlet {d} mm" for d in "XYZ"],
                *[f"Outlet tangent {d}" for d in "XYZ"],
                *[f"Stator X direction {d}" for d in "XYZ"],
                "Distance to tightest bend mm",
                "Predicted minimum radius mm",
                *[f"Force on outlet clamp {d} N" for d in "XYZ"],
            ]
        )
        for row in rows:
            w = row["witness"]
            r = row["refinements"][-1]
            writer.writerow(
                [
                    row["lead"],
                    w["station"],
                    row["length_mm"],
                    w["ei"],
                    w["modulus"],
                    *row["anchor_from_outlet_mm"],
                    *row["outlet_axis"],
                    *row["stator_x"],
                    r["position_from_exit_mm"],
                    r["radius_mm"],
                    *r["force_on_clamp_n"],
                ]
            )
    print(result["passing"], minimum, max_force)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lip", action="store_true")
    if parser.parse_args().lip:
        inspect_lip()
    else:
        main()
