"""Measure finger-pad approach, clutch travel and handwheel access on a reopened workstation."""

import argparse
from copy import copy
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service-fit" / "workstation"))
import check as station

RADIUS = 8.0
REACH = 80.0
SPACING = 0.6
WHEEL = "Spindle | 05 D-bore handwheel"
CAP = "Cartridge | Removable thumb cap"


def line(start, end):
    steps = max(1, math.ceil(float(np.linalg.norm(end - start)) / SPACING))
    return np.linspace(start, end, steps + 1)


class ObstacleField:
    def __init__(self, parts, desk_z):
        self.parts = parts
        self.desk_z = desk_z
        self.lo = np.asarray([part.low for part in parts])
        self.hi = np.asarray([part.high for part in parts])

    def margin(self, points, exclude):
        """Lower bound to surfaces from an exterior start, including the desktop half-space."""
        lo, hi = points.min(0), points.max(0)
        lower = np.linalg.norm(
            np.maximum(0, np.maximum(self.lo - hi, lo - self.hi)), axis=1
        )
        best = lo[2] - self.desk_z
        nearest = "Desktop"
        xyz = [Vector(x) for x in points]
        for index in np.argsort(lower):
            if lower[index] >= best:
                break
            if index in exclude:
                continue
            part = self.parts[index]
            tree = station.mounts.surface(part)
            # The approach may start deep inside a larger part. Closed-solid
            # membership matters even if its nearest surface is far away.
            if np.all(points[0] >= part.low) and np.all(points[0] <= part.high):
                if station.mounts.contains_center(tree, points[0], points[0]):
                    return -RADIUS, part.name
            for pt in xyz:
                dist = tree.find_nearest(pt, max(0.0, best) + 1e-5)[3]
                if dist is not None and dist < best:
                    nearest = (
                        part.instance_root + " / " if part.instance_root else ""
                    ) + part.name
                    best = dist
                    if best < RADIUS - 0.1:
                        return best - RADIUS - SPACING / 2, nearest
        return float(best - RADIUS - SPACING / 2), nearest


def transform(local, mat):
    return local @ mat[:3, :3].T + mat[:3, 3]


def assess(field, local_path, directions, mat, exclude, end_field=None, moving=None):
    # Use both ends of each sweep: sliding the clutch back or rolling the wheel
    # backwards needs a free insertion/withdrawal path at that endpoint too.
    world = transform(local_path, mat)
    stroke_gap, obstacle = field.margin(world, exclude | (moving or set()))
    if moving:
        # Both the finger and the selector mechanism translate by the same vector.
        # Their separation is constant throughout the release stroke.
        for i in moving:
            part = field.parts[i]
            distance = station.mounts.surface(part).find_nearest(Vector(world[0]))[3]
            gap = distance - RADIUS
            if gap < stroke_gap:
                stroke_gap, obstacle = gap, part.name
    result = dict(clear=False, gap_mm=round(stroke_gap, 3), nearest=obstacle)
    if stroke_gap <= 0:
        return result
    for direction in directions:
        vec = np.asarray(direction)
        gap = stroke_gap
        near = obstacle
        for end in (0, -1):
            pt = local_path[end]
            approach = line(pt + REACH * vec, pt)
            state = end_field if end == -1 and end_field is not None else field
            approach_gap, approach_part = state.margin(
                transform(approach, mat), exclude
            )
            if approach_gap < gap:
                gap, near = approach_gap, approach_part
            if gap <= 0:
                break
        if gap > result["gap_mm"] or not result["clear"]:
            result = dict(
                clear=gap > 0,
                gap_mm=round(gap, 3),
                nearest=near,
                approach_unit_local=np.round(vec, 5).tolist(),
                approach_unit_world=np.round(mat[:3, :3] @ vec, 5).tolist(),
            )
        if gap > 0 and gap >= stroke_gap - 0.0001:
            break
    return result


def directions(out, first, second):
    yield out
    for inclination in (40, 65, 80):
        tilt = math.radians(inclination)
        for az in range(0, 360, 45):
            angle = math.radians(az)
            yield math.cos(tilt) * out + math.sin(tilt) * (
                math.cos(angle) * first + math.sin(angle) * second
            )


def wheel_and_clutch(parts, name, mat, field):
    own = {
        part.name: (i, part)
        for i, part in enumerate(parts)
        if part.instance_root == name
    }
    wheel_index, wheel = own[WHEEL]
    cap_index, cap = own[CAP]
    moving_names = (
        "Spindle | 02 Sliding D dog collar",
        "Spindle | 03 Tapped selector fork",
        CAP,
        "Cartridge | M1.2 retaining screw",
    )
    released_parts = list(parts)
    offset = 2.35 * mat[:3, 2]
    for label in moving_names:
        i, part = own[label]
        shifted = copy(part)
        shifted.xyz, shifted.low, shifted.high = (
            part.xyz + offset,
            part.low + offset,
            part.high + offset,
        )
        shifted.tree = None
        released_parts[i] = shifted
    released = ObstacleField(released_parts, field.desk_z)
    decor = {
        i
        for i, p in enumerate(parts)
        if p.instance_root == name and p.name.startswith("Handwheel • ")
    }
    unit = np.eye(3)
    face_dirs = list(directions(unit[2], unit[0], unit[1]))
    top = np.max(((wheel.xyz - mat[:3, 3]) @ mat[:3, :3])[:, 2])
    # The same material point is carried around the rim as the handwheel turns.
    # Verify actual wheel contact at the start; the rotation axis carries this face.
    tree = station.mounts.surface(wheel)
    choices = []
    for start in range(0, 360, 30):
        arc = np.radians(np.linspace(start, start + 90, 50))
        xy = 18.0 * np.column_stack((np.cos(arc), np.sin(arc)))
        sample_at = np.array([*xy[0], top + 2])
        hit, normal, _, _ = tree.ray_cast(
            Vector(transform(sample_at, mat)), Vector(-mat[:3, 2]), 3
        )
        if hit is None or normal.dot(Vector(mat[:3, 2])) < 0.98:
            continue
        z = (np.asarray(hit) - mat[:3, 3]) @ mat[:3, 2]
        arc3 = np.column_stack((xy, np.full(len(xy), z + RADIUS)))
        choice = assess(released, arc3, face_dirs, mat, decor | {wheel_index})
        choice["starting_azimuth_deg"] = start
        choices.append(choice)
        if choice["clear"] and choice["gap_mm"] > 3:
            break
    assert choices, name
    wheel_result = max(choices, key=lambda row: (row["clear"], row["gap_mm"]))
    # The retaining screw is fitted through the moving cap. Locate first actual
    # sphere contact with the assembled button, including the head's projection.
    screw_index, screw = own["Cartridge | M1.2 retaining screw"]
    cap_local = (cap.xyz - mat[:3, 3]) @ mat[:3, :3]
    center = (cap_local.min(0) + cap_local.max(0)) / 2
    cluster = np.vstack((cap_local, (screw.xyz - mat[:3, 3]) @ mat[:3, :3]))
    trees = [station.mounts.surface(part) for part in (cap, screw)]
    reaches = list(directions(unit[0], unit[1], unit[2]))
    options = []
    offsets = [(0, 0)] + [(y, z) for y in (-6, 0, 6) for z in (-5, 0, 5) if y or z]
    if name == "Nosepiece index":
        offsets.extend(
            (y, z)
            for y in range(-10, 11, 2)
            for z in range(-8, 9, 2)
            if (y, z) not in offsets
        )
    for y, z in offsets:
        pad = center + np.array([0, y, z])
        low = cluster[:, 0].max()
        high = low + RADIUS + 0.02
        for _ in range(20):
            pad[0] = (low + high) / 2
            distances = [
                tree.find_nearest(Vector(transform(pad, mat)))[3] for tree in trees
            ]
            if min(distances) > RADIUS:
                high = pad[0]
            else:
                low = pad[0]
        pad[0] = high
        distances = [
            tree.find_nearest(Vector(transform(pad, mat)))[3] for tree in trees
        ]
        if abs(min(distances) - RADIUS) > 0.003:
            continue
        outward = [vec for vec in reaches if np.min((pad - cluster) @ vec) >= 0]
        clutch_path = line(pad, pad + 2.35 * unit[2])
        choice = assess(
            field,
            clutch_path,
            outward,
            mat,
            {cap_index, screw_index},
            released,
            {own[k][0] for k in moving_names[:2]},
        )
        choice["moving_button_contact"] = ("thumb cap", "retaining screw head")[
            int(np.argmin(distances))
        ]
        choice["pad_center_local_mm"] = np.round(pad, 4).tolist()
        options.append(choice)
        if choice["clear"] and choice["gap_mm"] > 1.5:
            break
    assert options, name
    clutch = max(options, key=lambda row: (row["clear"], row["gap_mm"]))
    return {"wheel_quarter_turn": wheel_result, "clutch_full_stroke": clutch}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--frame", type=int, default=350)
    p.add_argument("--require-all", action="store_true")
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    path = Path(bpy.data.filepath)
    scene = bpy.context.scene
    scene.frame_set(args.frame)
    parts, _ = station.gather()
    desks = [
        o
        for o in scene.objects
        if o.name in ("Desk", "Ground", "Infinite ground", "Studio floor")
        and o.type == "MESH"
    ]
    assert desks, "The workstation must provide its supporting surface."
    desk_z = max(
        float((o.matrix_world @ Vector(p)).z) for o in desks for p in o.bound_box
    )
    field = ObstacleField(parts, desk_z)
    results = {}
    for name, (_, mat) in station.stationdata().items():
        results[name] = wheel_and_clutch(parts, name, mat, field)
        print(name, results[name], flush=True)
    data = dict(
        native_sha256=station.sha(path),
        frame=args.frame,
        pad_radius_mm=RADIUS,
        approach_length_mm=REACH,
        pad_center_sample_max_spacing_mm=SPACING,
        wheel_face_contact_radius_mm=18,
        wheel_manual_rotation_deg=90,
        clutch_travel_mm=2.35,
        desktop_z_mm=desk_z,
        considered_geometry_count=len(parts),
        stations=results,
        method="Straight insertion and withdrawal to each end of a continuous pad path. Clear gaps subtract the pad radius and half the sample interval. A blocked route reports its first interference. The model represents a single spherical pad and gives no hand, grip-force or comfort qualification.",
    )
    args.out.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    if args.require_all:
        assert all(check["clear"] for r in results.values() for check in r.values()), (
            results
        )


if __name__ == "__main__":
    main()
