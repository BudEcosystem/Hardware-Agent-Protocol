"""Reopen the merged native. Execute with Blender -b FILE -P validation_stage.py.

Pass -- --output /tmp/result to keep receipts outside review/. A neutral assembly
used for development can also be checked with --neutral, omitting animation.
The subprocess needs uv's Python 3.12 python-fcl and shapely environments.
"""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

HERE = Path(__file__).resolve().parent
STAGE = HERE.parent / "stage-drive"
PREFIX = "Stage trial | "
STAY = "Stationary stay | "
STEP = STAGE / "cad/Stage-drive-first-article.step"
STEP_HASH = "a519d006ffa782b6b0c026b2017a635360ae7801056603425221f700d3d85edc"
STATION_COUNT = 8
sys.path.insert(0, str(STAGE))


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, STAGE / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def backup_paths(scratch, native):
    # Existing release checkers write relative to their module root. Give them
    # an isolated root and immutable symlinks to the two actual hashed inputs.
    (scratch / "cad").mkdir()
    (scratch / "review").mkdir()
    for source in [STEP, STAGE / "cad/parts.json"]:
        (scratch / "cad" / source.name).symlink_to(source)
    (scratch / "review/Stage-drive-study.blend").symlink_to(native)


def full_name(shape):
    return (shape.instance_root + " / " if shape.instance_root else "") + shape.name


def save_shapes(dest, shapes):
    arrays = {}
    names = []
    for i, shape in enumerate(shapes):
        names.append(full_name(shape))
        arrays["v" + str(i)] = shape.xyz
        arrays["f" + str(i)] = shape.faces
    np.savez(dest, names=names, **arrays)


def registration(solids, rows):
    assert len(solids) == len(rows) == 76
    summary = []
    with np.load(STAGE / "cad/assembly.npz") as mesh:
        for i, row in enumerate(rows):
            item = solids[PREFIX + row["name"]]
            vertices = mesh[f"v{i}"]
            triangles = mesh[f"f{i}"]
            # Blender can cycle a triangle's starting index without changing
            # its geometry. Compare each triangle as a set of vertex indices.
            assert np.array_equal(
                np.sort(item.faces, axis=1), np.sort(triangles, axis=1)
            ), row
            error = np.linalg.norm(item.xyz - vertices, axis=1).max()
            assert error < 0.0002, (row["name"], error)
            summary.append((float(error), row["name"]))
    value, neighbor = max(summary)
    return dict(
        count=len(summary),
        worst_world_vertex_error_mm=value,
        part=neighbor,
        topology="Same triangulated CAD face vertex indices for all 76 neutral solids.",
    )


def cross_distance(scratch):
    import fcl

    clearance = module("integrated_clearance", "clearance.py")
    clearance.P = scratch
    out = {}
    for label in ("region", "stays"):
        clearance.query(scratch / (label + ".npz"))
        rows = json.loads((scratch / "review/running-clearances.json").read_text())[
            "regions"
        ]
        if label == "stays":
            del rows["independent X and Y take-up towers, any pair of offsets"]
        out[label] = rows

    def read_objects(name):
        with np.load(scratch / (name + ".npz")) as arr:
            objects = []
            for i, name in enumerate(arr["names"]):
                verts, faces = arr[f"v{i}"], arr[f"f{i}"]
                objects.append((str(name), verts, faces, verts.min(0), verts.max(0)))
        return objects

    stays = read_objects("stays")
    groups = {}
    for item in read_objects("bodies"):
        groups.setdefault(item[0].split(" / ", 1)[0], []).append(item)
    geometries = {}

    def solid(item):
        key = id(item)
        if key not in geometries:
            geometries[key] = clearance.mesh(item[1], item[2])
        return geometries[key]

    def nearest(bodies, obstacles, obstacle_label):
        old = float("inf")
        closest = None
        pairs = []
        for body in bodies:
            for stay in obstacles:
                lower = np.linalg.norm(
                    np.maximum(np.maximum(stay[3] - body[4], body[3] - stay[4]), 0)
                )
                pairs.append((float(lower), body, stay))
        for lower, body, stay in sorted(pairs, key=lambda p: p[0]):
            if lower > old:
                break
            dist = fcl.distance(
                solid(body), solid(stay), fcl.DistanceRequest(), fcl.DistanceResult()
            )
            if dist < old:
                old, closest = dist, (body[0], stay[0])
        assert old > 0, (old, closest)
        return {
            "clearance_mm": old,
            "stage_member": closest[0],
            obstacle_label: closest[1],
        }

    out["neutral_and_swept_to_stays"] = {
        label: nearest(items, stays, "stationary_joint")
        for label, items in groups.items()
    }
    # A rotating shaft projects below its own belt plane. Compare both full
    # revolutions and the whole opposite-axis hardware, then present the belts
    # and service slots of each axis to these same opposite-axis envelopes.
    axes = clearance.AXES
    out["independent_XY_motion"] = {}
    for axis, opposite in [("AX03", "AX04"), ("AX04", "AX03")]:
        opposing = [
            item
            for label, items in groups.items()
            if label.startswith(opposite)
            for item in items
        ]
        relative = out["independent_XY_motion"][axis] = {}
        for label, items in groups.items():
            if label.startswith(axis) and "full turn" in label:
                relative[label] = nearest(items, opposing, "opposing_axis_member")
        packed = {}
        for i, (_, verts, faces, _, _) in enumerate(opposing):
            packed[f"v{i}"] = verts
            packed[f"f{i}"] = faces
        other_file = scratch / (opposite + "-occupied.npz")
        np.savez(other_file, names=[p[0] for p in opposing], **packed)
        clearance.AXES = [axis]
        clearance.query(other_file)
        running = json.loads((scratch / "review/running-clearances.json").read_text())[
            "regions"
        ]
        relative.update({k: v for k, v in running.items() if k.startswith(axis)})
    clearance.AXES = axes
    out["independent_XY_motion"]["both_belts_and_both_take_up_slots_Z_gap_mm"] = out[
        "region"
    ]["independent X and Y take-up towers, any pair of offsets"]["lower_mm"]
    write(scratch / "derived-distances.json", out)
    motion = module("integrated_phase", "motion.py")
    motion.P = scratch
    motion.run()


def evaluated_vertices(obj, graph):
    current = obj.evaluated_get(graph)
    mesh = current.to_mesh()
    try:
        co = np.empty(len(mesh.vertices) * 3, np.float32)
        mesh.vertices.foreach_get("co", co)
        matrix = np.asarray(current.matrix_world)
        return co.reshape((-1, 3)) @ matrix[:3, :3].T + matrix[:3, 3]
    finally:
        current.to_mesh_clear()


def face_areas(xy, faces):
    tri = xy[faces]
    u, v = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    return u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]


def least_signed_ratio(previous, current, faces, initial_area):
    # The signed twice-area of a triangle with linearly moving vertices is a
    # quadratic in segment time. Check its endpoints and every interior minimum.
    y0 = face_areas(previous, faces) / initial_area
    y1 = face_areas(current, faces) / initial_area
    yhalf = face_areas((previous + current) / 2, faces) / initial_area
    a = 2 * (y0 + y1 - 2 * yhalf)
    b = y1 - y0 - a
    candidates = (a > 1e-12) & (b < 0) & (-b < 2 * a)
    best = min(y0.min(), y1.min())
    if np.any(candidates):
        best = min(
            best, (y0[candidates] - b[candidates] ** 2 / (4 * a[candidates])).min()
        )
    return float(best)


def timeline(scene, rows):
    import bpy
    from mathutils.kdtree import KDTree
    from layout import Drive, profiles, PITCH

    # These are the public, saved review poses. Midway samples also check each
    # motion segment and both simultaneous drives in the actual evaluated scene.
    markers = [
        (1500, 0, 0),
        (1532, 1, 0),
        (1564, 0, 0),
        (1596, 0, 1),
        (1628, 0, 0),
        (1660, 0.5, 0.5),
        (1692, 0, 0),
    ]
    tests = []
    for (f0, x0, y0), (f1, x1, y1) in zip(markers, markers[1:]):
        for f in range(f0, f1):
            alpha = (f - f0) / (f1 - f0)
            tests.append(
                (f, (1 - alpha) * x0 + alpha * x1, (1 - alpha) * y0 + alpha * y1)
            )
    tests.append(markers[-1])
    scene.frame_set(350)
    graph = bpy.context.evaluated_depsgraph_get()
    ref = {}
    cap_geometry = {}
    previous_xy = {}
    for axis in ["AX03", "AX04"]:
        drive = Drive(axis)
        moving = {}
        for row in rows:
            if not row["name"].startswith(axis):
                continue
            group = row["group"]
            if "spindle bearing" in row["name"] and "inner race" in row["name"]:
                group = "remote"
            if "backside 626-2Z shielded outer race" in row["name"]:
                group = "idler"
            if group in ("knob", "remote", "idler"):
                name = PREFIX + row["name"]
                moving[name] = (
                    evaluated_vertices(bpy.data.objects[name], graph),
                    group,
                )
        factory = (
            "Coaxial stage control.001" if axis == "AX03" else "Coaxial stage control"
        )
        moving[factory] = (evaluated_vertices(bpy.data.objects[factory], graph), "knob")
        belt_name = PREFIX + axis + " 4 mm toothed belt"
        belt = evaluated_vertices(bpy.data.objects[belt_name], graph)
        outer, inner, _, _ = profiles(drive, 0)
        model = np.vstack([drive.world(outer), drive.world(inner)])
        index = KDTree(len(model))
        for i, (x, y) in enumerate(model):
            index.insert((x, y, 0), i)
        index.balance()
        correspond = [index.find((x, y, 0)) for x, y, z in belt]
        gaps = np.array([p[2] for p in correspond])
        valid = gaps < 0.0001
        assert np.mean(valid) > 0.99, (axis, np.max(gaps), np.mean(valid))
        ids = np.array([p[1] for p in correspond])[valid]
        ref[axis] = (drive, moving, belt_name, belt, valid, ids)
        obj = bpy.data.objects[belt_name]
        keys = obj.data.shape_keys
        assert len(keys.key_blocks) == 33 and all(
            key.interpolation == "KEY_LINEAR" for key in keys.key_blocks
        )
        assert all(
            point.interpolation == "LINEAR"
            for curve in keys.animation_data.action.fcurves
            for point in curve.keyframe_points
        )
        mesh = obj.data
        mesh.calc_loop_triangles()
        faces = np.empty(len(mesh.loop_triangles) * 3, np.int32)
        mesh.loop_triangles.foreach_get("vertices", faces)
        faces = faces.reshape((-1, 3))
        caps = faces[np.ptp(belt[faces, 2], axis=1) < 0.0001]
        area = face_areas(belt[:, :2], caps)
        assert np.all(np.abs(area) > 1e-6)
        cap_geometry[axis] = (caps, area)
        previous_xy[axis] = belt[:, :2]
    metrics = {}
    for axis in ref:
        metrics[axis] = dict(
            max_pulley_mount_error_mm=0.0,
            max_belt_vertex_error_mm=0.0,
            tracked_belt_vertices=int(ref[axis][4].sum()),
            total_belt_vertices=len(ref[axis][4]),
            rotating_stage_and_host_parts=len(ref[axis][1]),
            native_belt_cap_triangles=len(cap_geometry[axis][0]),
            minimum_continuous_cap_area_ratio=1.0,
        )
    for f, x, y in tests:
        scene.frame_set(f)
        graph = bpy.context.evaluated_depsgraph_get()
        for axis, phase_fraction in [("AX03", x), ("AX04", y)]:
            drive, moving, belt_name, belt, valid, ids = ref[axis]
            ang = (1 if axis == "AX03" else -1) * PITCH * phase_fraction / drive.r
            for name, (v, group) in moving.items():
                center = {"knob": drive.o, "remote": drive.d, "idler": drive.idler}[
                    group
                ]
                part_angle = ang if group != "idler" else -ang * drive.r / drive.ri
                rot = np.array(
                    [
                        [np.cos(part_angle), -np.sin(part_angle)],
                        [np.sin(part_angle), np.cos(part_angle)],
                    ]
                )
                expected = v.copy()
                expected[:, :2] = (v[:, :2] - center) @ rot.T + center
                actual = evaluated_vertices(bpy.data.objects[name], graph)
                err = float(np.linalg.norm(expected - actual, axis=1).max())
                metrics[axis]["max_pulley_mount_error_mm"] = max(
                    metrics[axis]["max_pulley_mount_error_mm"], err
                )
                assert err < 0.0003, (axis, f, name, err)
            outer, inner, _, _ = profiles(drive, PITCH * phase_fraction)
            arc = np.linspace(0, drive.L, len(outer), endpoint=False)
            outer_material = drive.sample(arc + PITCH * phase_fraction, drive.back)
            expected = np.vstack([drive.world(outer_material), drive.world(inner)])[ids]
            native_belt = evaluated_vertices(bpy.data.objects[belt_name], graph)
            current_xy = native_belt[:, :2]
            caps, area = cap_geometry[axis]
            ratio = least_signed_ratio(previous_xy[axis], current_xy, caps, area)
            assert ratio > 0, (axis, f, ratio)
            metrics[axis]["minimum_continuous_cap_area_ratio"] = min(
                metrics[axis]["minimum_continuous_cap_area_ratio"], ratio
            )
            previous_xy[axis] = current_xy
            actual = native_belt[valid]
            err = float(
                np.linalg.norm(
                    np.column_stack((expected, belt[valid, 2])) - actual, axis=1
                ).max()
            )
            metrics[axis]["max_belt_vertex_error_mm"] = max(
                metrics[axis]["max_belt_vertex_error_mm"], err
            )
            assert err < 0.004, (axis, f, belt_name, err)
    scene.frame_set(350)
    return dict(
        individual_and_simultaneous_index_cycle=markers,
        native_frames_evaluated=len(tests),
        cap_method="The signed area of each linearly moving triangle is quadratic. Endpoints and internal extrema were evaluated over every native interpolation segment; positive ratio means winding is retained.",
        checks=metrics,
        scope="Rotating stage hardware and fitted toothed belts; animation demonstrates indexing and does not command stage carriage displacement.",
    )


def verify(outfile, neutral):
    import bpy
    import fit
    from layout import AXES, Drive

    source = Path(bpy.data.filepath).resolve()
    assert digest(STEP) == STEP_HASH
    outfile.mkdir(parents=True, exist_ok=True)
    bpy.context.scene.frame_set(350)
    with tempfile.TemporaryDirectory(prefix="integrated-stage-") as folder:
        tmp = Path(folder)
        backup_paths(tmp, source)
        fit.F, fit.P = source, tmp
        fit.check()
        static = json.loads((tmp / "review/host-fit.json").read_text())
        ps, _ = fit.native.gather()
        solids = {p.name: p for p in ps if p.name.startswith(PREFIX)}
        rows = json.loads((STAGE / "cad/parts.json").read_text())
        static["released_world_geometry"] = registration(solids, rows)
        stays = [p for p in ps if p.name.startswith(STAY)]
        stations = sorted({p.instance_root for p in stays})
        assert len(stations) == STATION_COUNT and all(
            sum(p.instance_root == s for p in stays) == 5 for s in stations
        ), stations
        static["stationary_joint_instances"] = dict(parts=len(stays), stations=stations)
        save_shapes(tmp / "stays.npz", stays)
        lo, hi = np.array([25, -116, 83]), np.array([145, 38, 173])
        region = [p for p in ps if np.all(p.low <= hi) and np.all(p.high >= lo)]
        save_shapes(tmp / "region.npz", region)
        # Include the farther joints in their own distance check. Report the
        # coarse region bounds explicitly for the all-phase FCL nearest search.
        static["running_clearance_search_box_world_mm"] = [lo.tolist(), hi.tolist()]
        static["running_clearance_region_instances"] = len(region)
        across = []
        for axis in AXES:
            g = Drive(axis)
            for group, center in [("knob", g.o), ("remote", g.d)]:
                chosen = [
                    solids[PREFIX + r["name"]]
                    for r in rows
                    if r["name"].startswith(axis) and r["group"] == group
                ]
                for i, p in enumerate(
                    fit.sweepbody(chosen, center, axis + " " + group + " full turn")
                ):
                    p.name += " / slab " + str(i)
                    p.instance_root = None
                    across.append(p)
            for row in rows:
                if row["name"].startswith(axis):
                    from copy import copy

                    p = copy(solids[PREFIX + row["name"]])
                    p.name = axis + " neutral / " + p.name
                    across.append(p)
        save_shapes(tmp / "bodies.npz", across)
        subprocess.run(
            [
                "uv",
                "run",
                "--offline",
                "--no-project",
                "--python",
                "3.12",
                "--with",
                "python-fcl",
                "--with",
                "shapely",
                "python",
                str(Path(__file__).resolve()),
                "--numerical",
                str(tmp),
            ],
            check=True,
        )
        static["distances"] = json.loads((tmp / "derived-distances.json").read_text())
        phase = json.loads((tmp / "review/motion.json").read_text())
        phase["native_sha256"] = static["native_sha256"]
        phase["neutral_geometry"] = static["released_world_geometry"]
        if not neutral:
            phase["saved_animation"] = timeline(bpy.context.scene, rows)
        static["frame"] = 350
        static["STEP_mesh_npz_sha256"] = digest(STAGE / "cad/assembly.npz")
        static["stage_donor_sha256"] = digest(STAGE / "review/Stage-drive-study.blend")
        static["stationary_donor_sha256"] = digest(
            HERE.parent / "service-stay/review/Stay-workstation.blend"
        )
        static["scope"] = (
            "Nominal merged positive-drive geometry and eight removable forks at the registered stage position. Belt tracking, actual supplied part sizes, stage travel and loaded behavior require host measurements."
        )
        write(outfile / "stage-fit.json", static)
        write(outfile / "stage-motion.json", phase)


if __name__ == "__main__":
    if "--numerical" in sys.argv:
        cross_distance(Path(sys.argv[-1]))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--output", type=Path, default=HERE / "review")
        parser.add_argument("--neutral", action="store_true")
        args = parser.parse_args(
            sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
        )
        verify(args.output, args.neutral)
