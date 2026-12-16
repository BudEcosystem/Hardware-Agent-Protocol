"""Reopen a combined Gemko workstation and repeat the released operator/specimen checks."""

from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import runpy
import sys
import tempfile

import bpy
import numpy as np
from mathutils import Vector

P = Path(__file__).resolve().parent
D = P.parent
FRAMES = (350, 431, 495, 803, 1211)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pad_tests(frames, tmp):
    sys.path.insert(0, str(D / "remote-linkage"))
    import hand_access as h

    h.station.stationdata = lambda: {
        n: (
            n,
            np.array(
                o.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world
            ),
        )
        for n, o in h.station.stations().items()
    }
    evaluate = h.wheel_and_clutch
    directions = h.directions
    rows = []
    for f in frames:
        path = tmp / f"hand-{f}.json"
        sys.argv = [sys.argv[0], "--", "--frame", str(f), "--out", str(path)]
        h.wheel_and_clutch = evaluate
        h.directions = directions
        runpy.run_path(str(D / "stage-drive/hand_check.py"), run_name="__main__")
        rows.append(json.loads(path.read_text()))
    return rows


def eye_test(scene, frame):
    sys.path.insert(0, str(D))
    from manual_access import bounds, minimum_gap, segment

    scene.frame_set(frame)
    graph = bpy.context.evaluated_depsgraph_get()
    eyes = []
    obstacles = []
    for inst in graph.object_instances:
        o = inst.object
        if o.type not in ("MESH", "CURVE", "FONT") or o.hide_render:
            continue
        m = inst.matrix_world.copy()
        if o.name.startswith("Coated eye lens"):
            eyes.append(
                (
                    m @ Vector((0, 0, max(v.co.z for v in o.data.vertices))),
                    m.to_3x3().col[2].normalized(),
                )
            )
        is_host = any(
            c.name.startswith(("01 • Cast", "02 • Optics", "03 • Mechanical"))
            for c in o.original.users_collection
        )
        if is_host and not o.name.startswith(
            (
                "USB camera",
                "Camera",
                "C mount",
                "Sensor housing",
                "Selector grip",
                "Phototube beam selector",
            )
        ):
            continue
        if o.name.startswith("Studio") or o.name in (
            "Desk",
            "Ground",
            "Infinite ground",
        ):
            continue
        obstacles.append(
            dict(
                object=o.original.evaluated_get(graph),
                matrix=m,
                bbox=bounds([m @ Vector(v) for v in o.bound_box]),
            )
        )
    eyes.sort(key=lambda a: a[0].x)
    assert len(eyes) == 2
    ipd = ((eyes[1][0] + 15 * eyes[1][1]) - (eyes[0][0] + 15 * eyes[0][1])).length
    assert (
        abs(
            ipd
            - bpy.data.objects["Binocular • common prism bridge"]["reference_ipd_mm"]
        )
        < 1e-4
    )
    return dict(
        frame=frame,
        ipd_mm=ipd,
        axis_divergence_rad=eyes[0][1].angle(eyes[1][1]),
        cylinder_radius_mm=18,
        distances_from_lens_face_mm=[12, 92],
        eyes={
            k: minimum_gap(obstacles, segment(p + 92 * u, p + 12 * u), 18)
            for k, (p, u) in zip(("left", "right"), eyes)
        },
    )


def old_readers(scene, frames):
    view = load("combined_distal_geometry", D / "distal-reader/check.py")
    sys.modules.pop(
        "build", None
    )  # The independently released identity checker imports its own magazine build.
    fit = load("combined_slide_label_geometry", D.parent / "loader/identity/fit.py")
    fit.col = bpy.data.collections["Fixed slide identity station"]
    rows = []
    for f in frames:
        scene.frame_set(f)
        parts, _ = view.native.gather()
        lo = np.array([p.low for p in parts])
        hi = np.array([p.high for p in parts])
        hits = {}
        for st, data in view.SOURCES.items():
            for tag in data["ids"]:
                o = bpy.data.objects[view.build.PRE + st + " | Tag " + str(tag)]
                corners = np.array([o.matrix_world @ v.co for v in o.data.vertices[:4]])
                volume = view.frustum(np.asarray(data["eye"]), corners)
                hits[f"{st} tag {tag}"] = [
                    parts[i].name
                    for i in view.broad(volume, lo, hi)
                    if view.native.solid_hit(volume, parts[i])
                ]
        row = dict(frame=f, complete_optical_quiet_zone_blockers=hits)
        if f == 350:
            count, contacts, occlusion = fit.measure(
                scene, bpy.data.objects["Stage UID mark"], True
            )
            row["seated_specimen_label_camera"] = dict(
                tested_instances=count, occluders=occlusion
            )
        rows.append(row)
    return rows


def payload(scene):
    sys.path.insert(0, str(D))
    from slide_path import (
        animation,
        hierarchy,
        subpaths,
        local_mesh,
        triangle_intersects_box,
        contains_center,
    )
    from mathutils.bvhtree import BVHTree

    scene.frame_set(1)
    dg = bpy.context.evaluated_depsgraph_get()
    cache = {}
    held = []
    additions = []
    slide = bpy.data.objects["Specimen slide on stage"]
    ts, _ = animation(slide)
    frames = sorted(set(ts[:, 0]) | {ts[-1, -1]})
    assert (frames[0], frames[-1]) == (1, 312)
    for inst in dg.object_instances:
        obj = inst.object
        o = obj.original
        if obj.type not in ("MESH", "CURVE", "FONT") or obj.hide_render:
            continue
        carried = slide in hierarchy(o)
        new = (
            o.name.startswith(
                ("Rotor |", "Rotor rack |", "Rotor field |", "XY datum |")
            )
            or o.get("rotor_shell_bore")
            or o.get("rotor_bezel_relief")
            or o.get("rotor_part")
            or o.get("datum_group")
        )
        if not (carried or new):
            continue
        m = np.asarray(inst.matrix_world)
        v, f = local_mesh(obj, cache)
        if not len(f):
            continue
        v = v @ m[:3, :3].T + m[:3, 3]
        if carried:
            held.append((o.name, v))
        else:
            additions.append((o.name, v, np.asarray(f), v.min(0), v.max(0)))
    assert held and len(additions) > 400, (held, len(additions))
    xyz = np.vstack([v for _, v in held])
    low, high = xyz.min(0), xyz.max(0)
    path = subpaths(slide, frames)[:, :, 1:]
    clashes = []
    min_bbox = np.inf
    nearest = None
    for name, v, faces, a, b in additions:
        for i, span in enumerate(path):
            lo = low + span.min(0)
            hi = high + span.max(0)
            gap = float(np.linalg.norm(np.maximum(0, np.maximum(a - hi, lo - b))))
            if gap < min_bbox:
                min_bbox, nearest = gap, name
            if gap > 0:
                continue
            tri = v[faces]
            close = tri[((tri.max(1) >= lo) & (tri.min(1) <= hi)).all(1)]
            overlaps = any(triangle_intersects_box(t, lo, hi) for t in close)
            if not overlaps:
                overlaps = contains_center(
                    BVHTree.FromPolygons(v, faces, all_triangles=True), lo, hi
                )
            if overlaps:
                clashes.append([name, frames[i], frames[i + 1]])
    return dict(
        frames=[1, 312],
        intervals=len(path),
        members=[n for n, _ in held],
        start_envelope_mm=[low.tolist(), high.tolist()],
        rotor_and_stage_witness_obstacle_instances=len(additions),
        continuous_bezier_swept_envelope_intrusions=clashes,
        smallest_bounding_box_lower_bound_mm=min_bbox,
        closest_bbox=nearest,
        scope="Original payload solid and introduced/re-machined geometry, stationary stage/rotor during the slide exchange. All cubic controls enclose each segment.",
    )


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path, default=P / "review/hand-access.json")
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    native = Path(bpy.data.filepath)
    scene = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = scene
    frames = (350,) if a.quick else FRAMES
    out = dict(
        native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
        native_name=native.name,
        scope="Modeled spherical finger and eye-axis approaches, registered camera sight lines and carried glass/label/coverslip path; independent physical access and optical qualification are still required.",
    )
    with tempfile.TemporaryDirectory() as tmp:
        out["hand"] = pad_tests(frames, Path(tmp))
    out["ocular"] = [eye_test(scene, f) for f in frames]
    out["carried_specimen"] = payload(scene)
    out["optical"] = old_readers(scene, frames)
    passed = (
        all(
            v["clear"]
            for r in out["hand"]
            for st in r["stations"].values()
            for v in st.values()
        )
        and all(
            v.get("conservative_gap_mm", 0) > 0
            for r in out["ocular"]
            for v in r["eyes"].values()
        )
        and not out["carried_specimen"]["continuous_bezier_swept_envelope_intrusions"]
        and all(
            not blocked
            for r in out["optical"]
            for blocked in r["complete_optical_quiet_zone_blockers"].values()
        )
        and not out["optical"][0]["seated_specimen_label_camera"]["occluders"]
    )
    out["pass"] = passed
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(out, indent=2, allow_nan=False) + "\n")
    if not passed:
        raise ValueError("Access check failed; inspect " + str(a.output))


if __name__ == "__main__":
    run()
