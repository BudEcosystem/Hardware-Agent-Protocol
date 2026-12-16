"""Read the two focus-adjacent five-conductor branches from the saved workstation."""

import argparse
from pathlib import Path
import json
import sys
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service-fit" / "workstation"))
import check as station
from sheath_check import stations

sys.path.insert(0, str(HERE))
from loom import GUIDES


def inspect(name, parts):
    obj = bpy.data.objects[name + " • loom branch"]
    knots = obj.data.splines[0].bezier_points
    spans = [
        np.array(
            [obj.matrix_world @ v for v in (a.co, a.handle_right, b.handle_left, b.co)]
        )
        for a, b in zip(list(knots), list(knots)[1:])
    ]
    pts, sampling_bound, radii, length = stations(spans)
    radius = obj.data.bevel_depth
    limit = 5.0
    mins = {}
    active = [
        p
        for p in parts
        if np.all(p.high >= pts.min(0) - radius - limit)
        and np.all(p.low <= pts.max(0) + radius + limit)
        and p.name != obj.name
    ]
    for part in active:
        mask = np.all(
            (pts >= part.low - radius - limit) & (pts <= part.high + radius + limit),
            axis=1,
        )
        if part.name in (
            name + " • fan-in relief",
            name + " • tail relief",
            name + " • connector boot",
            name + " • cable backshell",
            name + " • plug bend relief",
            name + " • molded strain relief",
        ):
            # Only contact at the correct terminated end is intentional.
            term = pts[-1] if "fan-in" in part.name else pts[0]
            mask &= np.linalg.norm(pts - term, axis=1) > 5.0
        if not np.any(mask):
            continue
        tree = station.mounts.surface(part)
        samples = pts[mask]
        if station.mounts.contains_center(tree, samples[0], samples[0]):
            gap = -radius - sampling_bound
        else:
            gap = (
                min(tree.find_nearest(pt)[3] for pt in samples)
                - radius
                - sampling_bound
            )
        if gap < limit:
            label = (
                part.instance_root + " / " if part.instance_root else ""
            ) + part.name
            mins[label] = min(float(gap), mins.get(label, limit))
    return dict(
        contact_numbers=list(obj["contacts"]),
        endpoints_mm=pts[[0, -1]].tolist(),
        length_bounds_mm=length,
        minimum_bend_radius_bound_mm=min(radii),
        radius_bounds_by_span_mm=radii,
        sampling_bound_mm=sampling_bound,
        closest_parts_mm=dict(sorted(mins.items(), key=lambda row: row[1])[:12]),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    path = Path(bpy.data.filepath)
    donor = HERE.parent / "service-fit/workstation/review/Low-play-workstation.blend"
    records = []
    for target in (donor, path):
        bpy.ops.wm.open_mainfile(filepath=str(target))
        bpy.context.scene.frame_set(350)
        parts, _ = station.gather()
        records.append({name: inspect(name, parts) for name in GUIDES})
    rows = {}
    for name in GUIDES:
        old, new = [r[name] for r in records]
        assert old["contact_numbers"] == new["contact_numbers"]
        assert np.allclose(old["endpoints_mm"], new["endpoints_mm"], rtol=0, atol=1e-5)
        assert min(new["closest_parts_mm"].values()) > 0, (
            name,
            new["closest_parts_mm"],
        )
        assert new["minimum_bend_radius_bound_mm"] > 0
        new["additional_length_bounds_mm"] = [
            new["length_bounds_mm"][0] - old["length_bounds_mm"][1],
            new["length_bounds_mm"][1] - old["length_bounds_mm"][0],
        ]
        new["original_minimum_bend_radius_bound_mm"] = old[
            "minimum_bend_radius_bound_mm"
        ]
        new["original_length_bounds_mm"] = old["length_bounds_mm"]
        new["original_closest_parts_mm"] = old["closest_parts_mm"]
        print(name, new["closest_parts_mm"], flush=True)
        rows[name] = new
    result = dict(
        native_sha256=station.sha(path), source_sha256=station.sha(donor), branches=rows
    )
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
