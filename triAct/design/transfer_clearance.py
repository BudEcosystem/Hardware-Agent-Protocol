"""Verify the saved slot-04 loader's moving structure and stage-clip handoff.

blender -b review/TriAct.blend --python-exit-code 1 -P transfer_clearance.py
An optional argument after -- selects the JSON report destination.
"""

import hashlib
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from slide_path import (
    TOLERANCE_MM,
    check_detector,
    contains_center,
    driver_envelope,
    hierarchy,
    local_mesh,
    triangle_intersects_box,
)  # noqa: E402


def motion_curve(obj, frames):
    """Each coordinate is monotone inside its keyed spans; enclose by endpoints."""
    locations = np.zeros((len(frames), 3))
    for curve in obj.animation_data.action.fcurves:
        assert curve.data_path == "location" and not curve.modifiers, obj.name
        keys = list(curve.keyframe_points)
        for left, right in zip(keys, keys[1:]):
            assert round(left.co.x) == left.co.x and round(right.co.x) == right.co.x
            if left.interpolation == "LINEAR":
                continue
            assert left.interpolation == "BEZIER"
            for axis in (0, 1):
                control = [
                    left.co[axis],
                    left.handle_right[axis],
                    right.handle_left[axis],
                    right.co[axis],
                ]
                d = np.diff(control)
                assert min(d) >= -1e-4 or max(d) <= 1e-4, (obj.name, control)
        locations[:, curve.array_index] = [
            curve.evaluate(f) - curve.evaluate(1) for f in frames
        ]
    return locations


def components(scene):
    scene.frame_set(1)
    graph = bpy.context.evaluated_depsgraph_get()
    cache, seen = {}, set()
    parts = []
    for item in graph.object_instances:
        obj = item.object
        if (
            not item.is_instance
            or obj.type not in {"MESH", "CURVE", "FONT"}
            or obj.hide_render
        ):
            continue
        transform = np.asarray(item.matrix_world)
        key = (obj.original.as_pointer(), transform.tobytes())
        if key in seen:
            continue
        seen.add(key)
        chain = list(hierarchy(obj.original))
        names = [ancestor.name for ancestor in chain]
        if "Specimen slide on stage" in names:
            continue  # slide_path.py checks this carried body separately.
        local, faces = local_mesh(obj, cache)
        if not len(faces):
            continue
        xyz = local @ transform[:3, :3].T + transform[:3, 3]
        movable = "Slide transfer X" in names
        # Evaluate every possible assembly. Drivers used on the screw, wheels
        # and fixed clip have conservative rotational envelopes in this screen.
        envelope = driver_envelope(obj.original, xyz)
        driven = envelope is not None
        lo, hi = envelope if driven else (xyz.min(0), xyz.max(0))
        active = [a.name for a in chain if a.animation_data and a.animation_data.action]
        parts.append(
            dict(
                name=obj.name,
                xyz=xyz,
                faces=faces,
                low=lo,
                high=hi,
                active=active,
                driven=driven,
                moving=movable,
                drive=obj.name.startswith(("X •", "Y •"))
                and obj.original
                in bpy.data.collections["Slide transfer station"].objects[:],
            )
        )
    return parts


def relative_ranges(first, second, curves):
    total_low = total_high = 0
    for name in set(first) ^ set(second):
        d = curves[name] if name in first else -curves[name]
        total_low = total_low + np.minimum(d[:-1], d[1:])
        total_high = total_high + np.maximum(d[:-1], d[1:])
    return total_low, total_high


def intervals(indices, frames):
    if not len(indices):
        return []
    groups = np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1)
    return [[float(frames[g[0]]), float(frames[g[-1] + 1])] for g in groups]


def screen(scene):
    frames = np.arange(1, scene.frame_end + 0.01, 0.25)
    parts = components(scene)
    moving = [p for p in parts if p["moving"]]
    names = {n for p in parts for n in p["active"]}
    curves = {n: motion_curve(bpy.data.objects[n], frames) for n in names}
    range_cache, pair_count = {}, 0
    drive_pairs = []
    hits = []
    for p in moving:
        for q in parts:
            if p is q or (q["moving"] and q["name"] < p["name"]):
                continue
            if set(p["active"]) == set(q["active"]) and not (
                p["driven"] or q["driven"]
            ):
                continue  # fixed-together components have no relative travel
            pair_count += 1
            key = (tuple(p["active"]), tuple(q["active"]))
            if key not in range_cache:
                rlo, rhi = relative_ranges(*key, curves)
                zeros = np.zeros((len(frames) - 1, 3))
                rlo, rhi = zeros + rlo, zeros + rhi
                range_cache[key] = (rlo, rhi, rlo.min(0), rhi.max(0))
            rlo, rhi, span_lo, span_hi = range_cache[key]
            if np.any(p["low"] + span_lo >= q["high"]) or np.any(
                p["high"] + span_hi <= q["low"]
            ):
                continue
            lo = p["low"] + rlo + TOLERANCE_MM
            hi = p["high"] + rhi - TOLERANCE_MM
            possible = np.flatnonzero(
                np.all((lo < q["high"]) & (hi > q["low"]), axis=1)
            )
            if len(possible) and p["drive"] and q["drive"]:
                # A solid AABB cannot represent a bearing bore, mating thread
                # or a belt clamp gripping a moving land. xy_motion.py tests
                # the actual drive mesh pairs and guide / end-stop dimensions.
                drive_pairs.append([p["name"], q["name"]])
                continue
            bad = []
            if len(possible):
                triangles = q["xyz"][q["faces"]]
                tree = None
                observed = {}
                for i in possible:
                    box = (lo[i].tobytes(), hi[i].tobytes())
                    if box not in observed:
                        problem = q["driven"] or triangle_intersects_box(
                            triangles, lo[i], hi[i]
                        )
                        center = (lo[i] + hi[i]) * 0.5
                        if not problem and np.all(
                            (q["low"] < center) & (center < q["high"])
                        ):
                            if tree is None:
                                tree = BVHTree.FromPolygons(
                                    q["xyz"].tolist(),
                                    q["faces"].tolist(),
                                    all_triangles=True,
                                )
                            problem = contains_center(tree, lo[i], hi[i])
                        observed[box] = problem
                    if observed[box]:
                        bad.append(i)
            if bad:
                hits.append(
                    dict(
                        moving=p["name"],
                        obstacle=q["name"],
                        frames=intervals(np.array(bad), frames),
                    )
                )
    return dict(
        moving_parts=len(moving),
        installed_parts=len(parts),
        tested_pairs=pair_count,
        tolerance_mm=TOLERANCE_MM,
        quarter_frame_swept_intervals=len(frames) - 1,
        overlapping_drive_envelopes_checked_by_xy_motion=drive_pairs,
        intrusions=hits,
    )


def retainer_check(scene):
    stage = bpy.data.collections["Installed system"]
    graph = bpy.context.evaluated_depsgraph_get()

    def obj(name):
        return stage.all_objects[name].evaluated_get(graph)

    def bounds(name):
        o = bpy.data.objects[name].evaluated_get(graph)
        coords = np.array([o.matrix_world @ Vector(c) for c in o.bound_box])
        return coords.min(0), coords.max(0)

    samples = []
    pad_contacts = []
    for f in range(1, 313):
        scene.frame_set(f)
        shoe_high = bounds("Stage holder • cam contact shoe")[1]
        disk = obj("Clip servo • eccentric cam")
        # Actual turned cylinder, not its rotated rectangular bound.
        cam_y = min((disk.matrix_world @ v.co).y for v in disk.data.vertices)
        shoe_gap = cam_y - shoe_high[1]
        assert abs(shoe_gap) < 0.005, (f, "cam follower", shoe_gap)
        glass_low, glass_high = bounds("Glass slide")
        if f <= 130 or 196 <= f <= 295:
            for name, near in (
                ("Jaw • compliant edge pad", True),
                ("Jaw • compliant edge pad.001", False),
            ):
                low, high = bounds(name)
                edge = (glass_low[1] - high[1]) if near else (low[1] - glass_high[1])
                span = np.minimum(glass_high, high) - np.maximum(glass_low, low)
                assert abs(edge) < 0.001 and span[0] >= 9.14 and span[2] >= 0.999, (
                    f,
                    name,
                    edge,
                    span,
                )
                pad_contacts.append((span[0], span[2]))
        jaw_low, jaw_high = bounds("Stage holder • sprung jaw")
        overlap_x = min(glass_high[0], jaw_high[0]) - max(glass_low[0], jaw_low[0])
        edge_gap = glass_low[1] - jaw_high[1]
        if overlap_x > 0:
            assert edge_gap >= -0.001, (f, "slide clamp", edge_gap)
            if 1 <= f <= 292:
                assert edge_gap > 1.39, (f, "clip opened during transfer", edge_gap)
        samples.append(shoe_gap)
    scene.frame_set(295)
    assert (
        abs(bounds("Glass slide")[0][1] - bounds("Stage holder • sprung jaw")[1][1])
        < 0.001
    )
    assert (
        abs(bpy.data.objects["Slide jaw near"].evaluated_get(graph).location.y) < 0.001
    )
    assert (
        abs(bounds("Glass slide")[0][2] - bounds("Stage register • support land")[1][2])
        < 0.001
    )
    return dict(
        frames=len(samples),
        max_cam_follower_gap_mm=round(max(abs(v) for v in samples), 4),
        seated_before_release_frame=295,
        nominal_opposed_pad_overlap_xz_mm=np.round(
            np.min(pad_contacts, axis=0), 3
        ).tolist(),
    )


if __name__ == "__main__":
    check_detector()
    scene = bpy.data.scenes["02 · Installed workstation"]
    bpy.context.window.scene = scene
    result = screen(scene)
    print("Rigid-path screening", json.dumps(result["intrusions"]), flush=True)
    result["clip"] = retainer_check(scene)
    result["sha256"] = hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()
    result["scope"] = (
        "Rigid transfer structure vs installed stand, fixed fittings, loader and moving magazine on slot 04. Continuous conservative moving-part bounds against obstacle surfaces or driven-part envelopes. Relative translations use monotone keyed intervals. Internal drive mating is covered by the drive check, and carried glass by slide_path.py. Bench grip, force and deformation require physical tests."
    )
    dest = (
        Path(sys.argv[sys.argv.index("--") + 1])
        if "--" in sys.argv
        else Path(bpy.data.filepath).with_name("transfer-clearance.json")
    )
    dest.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    assert not result["intrusions"], "Transfer motion has unresolved interference"
