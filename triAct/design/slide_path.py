"""Screen the carried slide envelope against installed geometry throughout the exchange.

Run in Blender against the saved review assembly. Boundary contact with the stage,
grip pads and cassette rails is permitted. Positive-volume envelope intrusions
require review. The payload box encloses the glass, label, target and coverslip.
"""

import ast
import hashlib
import re
import json
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

TOLERANCE_MM = 0.01


def animation(obj):
    action = obj.animation_data.action if obj.animation_data else None
    if not action:
        return None
    curves = sorted(action.fcurves, key=lambda fc: fc.array_index)
    assert [fc.data_path for fc in curves] == ["location"] * 3
    assert [fc.array_index for fc in curves] == [0, 1, 2]
    axes, abscissa = [], None
    for curve in curves:
        assert not curve.modifiers
        keys = list(curve.keyframe_points)
        spans = []
        for a, b in zip(keys, keys[1:]):
            assert a.interpolation in {"LINEAR", "BEZIER"}
            if a.interpolation == "LINEAR":
                spans.append(
                    [a.co, a.co.lerp(b.co, 1 / 3), a.co.lerp(b.co, 2 / 3), b.co]
                )
            else:
                spans.append([a.co, a.handle_right, b.handle_left, b.co])
        data = np.asarray(spans, dtype=float)
        if abscissa is None:
            abscissa = data[:, :, 0]
        else:
            assert np.allclose(abscissa, data[:, :, 0], atol=1e-4, rtol=0)
        axes.append(data[:, :, 1] - keys[0].co.y)
    return abscissa, np.stack(axes, axis=-1)


def hierarchy(obj):
    while obj:
        yield obj
        obj = obj.parent


def split(points, u):
    """De Casteljau subdivision of a (frame,XYZ) control polygon."""
    a = points[:-1] * (1 - u) + points[1:] * u
    b = a[:-1] * (1 - u) + a[1:] * u
    c = b[0] * (1 - u) + b[1] * u
    return np.stack([points[0], a[0], b[0], c]), np.stack([c, b[1], a[2], points[3]])


def parameter(span, frame):
    if abs(frame - span[0, 0]) < 1e-6:
        return 0.0
    if abs(frame - span[-1, 0]) < 1e-6:
        return 1.0
    assert np.all(np.diff(span[:, 0]) >= 0)
    lo, hi = 0.0, 1.0
    for _ in range(35):
        u = (lo + hi) * 0.5
        value = split(span, u)[0][-1, 0]
        if value < frame:
            lo = u
        else:
            hi = u
    return (hi + lo) * 0.5


def subpaths(obj, frames):
    data = animation(obj)
    if data is None:
        return None
    times, values = data
    path = np.concatenate((times[:, :, None], values), axis=2)
    result = []
    for start, end in zip(frames, frames[1:]):
        if end <= times[0, 0] or start >= times[-1, -1]:
            key = values[0, 0] if end <= times[0, 0] else values[-1, -1]
            result.append(
                np.column_stack((np.linspace(start, end, 4), np.tile(key, (4, 1))))
            )
            assert all(
                c.extrapolation == "CONSTANT" for c in obj.animation_data.action.fcurves
            )
            continue
        index = np.searchsorted(times[:, -1], start, side="right")
        span = path[index]
        assert span[0, 0] <= start < end <= span[-1, 0]
        u, v = parameter(span, start), parameter(span, end)
        section = split(split(span, v)[0], u / v)[1]
        result.append(section)
    return np.stack(result)


def relative_bounds(obj, slide_path, frames, cache):
    names = tuple(
        p.name for p in hierarchy(obj) if p.animation_data and p.animation_data.action
    )
    if names not in cache:
        relative = slide_path[:, :, 1:].copy()
        additional_low = np.zeros((len(relative), 3))
        additional_high = additional_low.copy()
        for name in names:
            parent = bpy.data.objects[name]
            motion = subpaths(parent, frames)
            if parent.parent:
                assert np.allclose(
                    np.asarray(
                        parent.parent.evaluated_get(
                            bpy.context.evaluated_depsgraph_get()
                        ).matrix_world
                    )[:3, :3],
                    np.eye(3),
                ), name
            for j, segment in enumerate(motion):
                delta = segment[:, 1:]
                if np.allclose(segment[:, 0], slide_path[j, :, 0], atol=0.0001, rtol=0):
                    relative[j] -= delta
                else:
                    additional_low[j] -= delta.max(axis=0)
                    additional_high[j] -= delta.min(axis=0)
        cache[names] = (
            relative.min(axis=1) + additional_low,
            relative.max(axis=1) + additional_high,
        )
    return cache[names]


def affine(expr, name):
    """Reduce a spring driver's formula to coefficient and intercept."""
    if isinstance(expr, ast.Constant):
        return 0.0, float(expr.value)
    if isinstance(expr, ast.Name) and expr.id == name:
        return 1.0, 0.0
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.USub):
        a, b = affine(expr.operand, name)
        return -a, -b
    assert isinstance(expr, ast.BinOp)
    a, b = affine(expr.left, name)
    c, d = affine(expr.right, name)
    if isinstance(expr.op, ast.Add):
        return a + c, b + d
    if isinstance(expr.op, ast.Sub):
        return a - c, b - d
    if isinstance(expr.op, ast.Mult) and a * c == 0:
        return a * d + b * c, b * d
    assert isinstance(expr.op, ast.Div) and c == 0 and d != 0
    return a / d, b / d


def driver_envelope(obj, xyz):
    """Full-turn cylinder or affine spring envelope in the frame-one reference."""
    driven = [
        p for p in hierarchy(obj) if p.animation_data and p.animation_data.drivers
    ]
    if not driven:
        return None
    assert len(driven) == 1, obj.name
    root = driven[0].evaluated_get(bpy.context.evaluated_depsgraph_get())
    obj = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    channels = list(root.animation_data.drivers)
    m = root.matrix_world.copy()
    origin = np.asarray(m.translation)
    if len(channels) == 1 and channels[0].data_path == "rotation_euler":
        # Axis of rotation measured by changing only the driven Euler channel.
        rot = root.rotation_euler.copy()
        init = rot.to_matrix()
        rot[channels[0].array_index] += np.pi / 2
        axis = (rot.to_matrix() @ init.transposed()).to_quaternion().axis
        if root.parent:
            axis = root.parent.matrix_world.to_3x3() @ axis
        axis = np.asarray(axis.normalized())
        radii = xyz - origin
        z = radii @ axis
        radius = np.linalg.norm(radii - z[:, None] * axis, axis=1).max()
        a, b = origin + z.min() * axis, origin + z.max() * axis
        radial = radius * np.sqrt(np.maximum(0, 1 - axis * axis))
        return np.minimum(a, b) - radial, np.maximum(a, b) + radial
    assert root == obj and all(
        c.data_path in ("location", "scale") for c in channels
    ), obj.name
    assert np.allclose(np.asarray(root.rotation_euler), 0), obj.name
    if root.parent:
        assert np.allclose(np.asarray(root.parent.matrix_world)[:3, :3], np.eye(3))
    base = np.asarray(root.scale)
    local = (xyz - origin) / base
    endpoints = {}
    for channel in channels:
        driver = channel.driver
        assert len(driver.variables) == 1
        var = driver.variables[0]
        target = var.targets[0]
        match = re.fullmatch(r"location\[(\d)\]", target.data_path)
        assert match
        i = int(match.group(1))
        _, value = animation(target.id)
        curve = next(
            c for c in target.id.animation_data.action.fcurves if c.array_index == i
        )
        value = value[:, :, i] + curve.keyframe_points[0].co.y
        a, b = affine(ast.parse(driver.expression, mode="eval").body, var.name)
        extent = np.array([value.min(), value.max()]) * a + b
        endpoints[(channel.data_path, channel.array_index)] = sorted(extent)
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    for i in range(3):
        positions = endpoints.get(("location", i), [obj.location[i]] * 2)
        scales = endpoints.get(("scale", i), [base[i]] * 2)
        products = np.outer([local[:, i].min(), local[:, i].max()], scales)
        offset = origin[i] - obj.location[i]
        low[i] = offset + positions[0] + products.min()
        high[i] = offset + positions[-1] + products.max()
    return low, high


def triangle_intersects_box(tri, low, high):
    """Separating-axis test for a triangle against a shrunken axis-aligned box."""
    center = (low + high) * 0.5
    half = (high - low) * 0.5
    mask = np.all(tri.max(axis=1) >= low, axis=1) & np.all(
        tri.min(axis=1) <= high, axis=1
    )
    tri = tri[mask] - center
    if len(tri) == 0:
        return False
    edges = np.roll(tri, -1, axis=1) - tri
    axes = [np.cross(edges[:, 0], edges[:, 1])]
    for edge in np.moveaxis(edges, 1, 0):
        axes.extend(np.cross(edge, direction) for direction in np.eye(3))
    live = np.ones(len(tri), dtype=bool)
    for axis in axes:
        projections = np.einsum("nij,nj->ni", tri, axis)
        radius = np.abs(axis) @ half
        live &= (projections.min(axis=1) <= radius + 1e-9) & (
            projections.max(axis=1) >= -radius - 1e-9
        )
        if not live.any():
            return False
    return True


def contains_center(tree, low, high):
    # When no boundary triangle enters the box, an enclosing closed shell is
    # the remaining case. Cast away from edges in a non-axis-aligned direction.
    origin = Vector((low + high) / 2)
    ray = Vector((0.93217, 0.32171, 0.16739)).normalized()
    count = 0
    while True:
        hit, _, face, _ = tree.ray_cast(origin, ray)
        if face is None:
            return count % 2 == 1
        origin = hit + ray * 0.0002
        count += 1
        assert count < 1000, "Ray crossing did not converge"


def check_detector():
    # A vertical obstacle cuts a long swept box only between the end poses.
    face = np.array([[[5.0, -2.0, 0.0], [5.0, 2.0, 0.0], [5.0, 0.0, 2.0]]])
    half = np.array([1.0, 1.0, 1.0]) - TOLERANCE_MM
    for x in (0.0, 10.0):
        center = np.array([x, 0.0, 0.0])
        assert not triangle_intersects_box(face, center - half, center + half)
    assert triangle_intersects_box(face, -half, np.array([10.0, 0.0, 0.0]) + half)
    support = np.array([[[-2.0, -2.0, -1.0], [2.0, -2.0, -1.0], [0.0, 2.0, -1.0]]])
    assert not triangle_intersects_box(support, -half, half)
    # Corner overlap in all three coordinate projections can still miss a box.
    corner = np.array([[[0.8, 2.0, 2.0], [2.0, 0.8, 2.0], [2.0, 2.0, 0.8]]])
    assert not triangle_intersects_box(corner, -half, half)


def local_mesh(obj, cache):
    key = obj.original.as_pointer()
    if key not in cache:
        mesh = obj.to_mesh()
        try:
            mesh.calc_loop_triangles()
            xyz = np.empty(3 * len(mesh.vertices), dtype=np.float32)
            faces = np.empty(3 * len(mesh.loop_triangles), dtype=np.int32)
            mesh.vertices.foreach_get("co", xyz)
            mesh.loop_triangles.foreach_get("vertices", faces)
            cache[key] = (xyz.reshape(-1, 3), faces.reshape(-1, 3))
        finally:
            obj.to_mesh_clear()
    return cache[key]


def check():
    check_detector()
    scene = bpy.data.scenes["02 · Installed workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(1)
    graph = bpy.context.evaluated_depsgraph_get()
    slide = bpy.data.objects["Specimen slide on stage"]
    times, _ = animation(slide)
    assert times[0, 0] == 1 and times[-1, -1] == scene.frame_end == 312
    meshes, motion_cache = {}, {}
    carried = []
    obstacles = []
    seen = set()
    for item in graph.object_instances:
        obj = item.object
        if (
            not item.is_instance
            or obj.type not in ("CURVE", "MESH", "FONT")
            or obj.hide_render
        ):
            continue
        local, faces = local_mesh(obj, meshes)
        if not len(faces):
            continue
        transform = np.asarray(item.matrix_world)
        xyz = local @ transform[:3, :3].T + transform[:3, 3]
        key = (obj.original.as_pointer(), transform.tobytes())
        if key in seen:
            continue
        seen.add(key)
        original = obj.original
        if any(p.animation_data for p in hierarchy(original)):
            assert np.allclose(transform, np.asarray(obj.matrix_world), atol=0.0001), (
                "Moving assembly has an extra instance transform"
            )
        if slide in hierarchy(original):
            carried.append((obj.name, xyz))
        else:
            obstacles.append((original, xyz, faces))
    assert sum(name == "Glass slide" for name, _ in carried) == 1
    points = np.concatenate([p for _, p in carried])
    low, high = points.min(axis=0), points.max(axis=0)
    # Analytic Bezier convex-hull bounds enclose every in-between pose. When
    # two axes vary together this may include space outside the actual path.
    frames = set(times[:, 0]) | {times[-1, -1]}
    active = {
        p
        for obj, _, _ in obstacles
        for p in hierarchy(obj)
        if p.animation_data and p.animation_data.action
    }
    for p in active:
        ts, _ = animation(p)
        frames.update(x for x in ts[:, 0] if 1 <= x <= scene.frame_end)
        if 1 <= ts[-1, -1] <= scene.frame_end:
            frames.add(ts[-1, -1])
    frames = np.array(sorted(frames))
    slide_curve = subpaths(slide, frames)
    findings = []
    for original, xyz, faces in obstacles:
        name = original.name
        lower, upper = relative_bounds(original, slide_curve, frames, motion_cache)
        mins = low + lower + TOLERANCE_MM
        maxes = high + upper - TOLERANCE_MM
        driven = driver_envelope(original, xyz)
        obj_low, obj_high = (
            driven if driven is not None else (xyz.min(axis=0), xyz.max(axis=0))
        )
        spans = np.where(
            np.all(maxes > obj_low, axis=1) & np.all(mins < obj_high, axis=1)
        )[0]
        if not len(spans):
            continue
        triangles = xyz[faces]
        tree = None
        flagged = []
        for j in spans:
            lo, hi = mins[j], maxes[j]
            collision = driven is not None or triangle_intersects_box(triangles, lo, hi)
            center = (lo + hi) / 2
            if not collision and np.all(center > obj_low) and np.all(center < obj_high):
                if tree is None:
                    tree = BVHTree.FromPolygons(
                        xyz.tolist(), faces.tolist(), all_triangles=True
                    )
                collision = contains_center(tree, lo, hi)
            if collision:
                flagged.append([int(frames[j]), int(frames[j + 1])])
        if flagged:
            findings.append({"obstacle": name, "frame_intervals": flagged})
    return {
        "scene": scene.name,
        "frames": [1, scene.frame_end],
        "motion_intervals": len(frames) - 1,
        "payload_parts": sorted(n for n, _ in carried),
        "payload_start_aabb_mm": [low.round(4).tolist(), high.round(4).tolist()],
        "installed_obstacle_instances": len(obstacles),
        "boundary_tolerance_mm": TOLERANCE_MM,
        "detector_controls": [
            "midpath obstruction",
            "coplanar support",
            "nonintersecting oblique face",
        ],
        "envelope_intrusions": findings,
        "scope": "One stage to slot 04 round trip. Continuous relative translation bounds of the complete payload box against render-visible installed geometry. Obstacle surfaces and enclosing closed shells are checked. Driven rotations use all-angle cylinder bounds and driven springs use conservative full-stroke boxes. A flagged interval can include unused space around the bevels, label or between axes. Actual grip and flexure under load require physical tests.",
    }


if __name__ == "__main__":
    import sys

    blend = Path(bpy.data.filepath)
    report = check()
    report["sha256"] = hashlib.sha256(blend.read_bytes()).hexdigest()
    output = (
        Path(sys.argv[sys.argv.index("--") + 1])
        if "--" in sys.argv
        else blend.with_name("slide-path.json")
    )
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["envelope_intrusions"], indent=2))
    if report["envelope_intrusions"]:
        raise ValueError(f"Payload envelope needs review. See {output}")
