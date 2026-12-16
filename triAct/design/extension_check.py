"""Inspect the installed loader cable. Blender scene and file remain unmodified.

blender -b review/TriAct.blend --python-exit-code 1 -P extension_check.py
Pass -- --baseline to measure an older assembly with its side-entry EXT jack.
"""

import json
import math
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def curve_measurements(cable):
    points = cable.data.splines[0].bezier_points
    sample_points = []
    length = 0.0
    radius = math.inf
    max_step = 0.0
    nodes, weights = np.polynomial.legendre.leggauss(16)
    for a, b in zip(points, points[1:]):
        p = np.array(
            [
                cable.matrix_world @ pt
                for pt in (a.co, a.handle_right, b.handle_left, b.co)
            ]
        )
        tangent = 3 * np.diff(p, axis=0)
        # The derivative is a quadratic Bezier within the convex hull of these
        # tangent vectors. This bounds arc length between consecutive samples.
        speed_bound = np.linalg.norm(tangent, axis=1).max()
        n = max(2, math.ceil(speed_bound / 0.5))
        max_step = max(max_step, speed_bound / n)

        def derivative(t):
            return (
                (1 - t) ** 2 * tangent[0]
                + 2 * (1 - t) * t * tangent[1]
                + t * t * tangent[2]
            )

        length += (
            np.dot(
                weights, np.linalg.norm(derivative((nodes[:, None] + 1) / 2), axis=1)
            )
            / 2
        )
        t = np.linspace(0, 1, n + 1)[:, None]
        u = 1 - t
        sample_points.append(
            u**3 * p[0] + 3 * u**2 * t * p[1] + 3 * u * t**2 * p[2] + t**3 * p[3]
        )
        d = derivative(t)
        dd = 2 * (u * (tangent[1] - tangent[0]) + t * (tangent[2] - tangent[1]))
        cross = np.linalg.norm(np.cross(d, dd), axis=1)
        curved = cross > 1e-8
        if np.any(curved):
            radius = min(
                radius, np.min(np.linalg.norm(d[curved], axis=1) ** 3 / cross[curved])
            )
    return np.vstack(sample_points), float(length), float(radius), float(max_step)


def evaluate_route(baseline=False):
    window = bpy.context.window
    old_scene, old_layer = window.scene, window.view_layer
    scene = bpy.data.scenes["02 · Installed workstation"]
    frame = scene.frame_current
    try:
        window.scene = scene
        scene.frame_set(1)
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()
        data = bpy.data.objects
        cable = data["Slide station • hub umbilical"]
        points, length, bend, step = curve_measurements(cable)
        jacket = cable.data.bevel_depth
        # Calculated distance to a triangle mesh is 1-Lipschitz. Subtract half
        # the maximum arc step and jacket radius for a continuous clearance bound.
        exclude = {
            cable.name,
            "Local controller • moulded boot",
            "Hub extension • moulded boot",
        }
        best = math.inf
        nearest = None
        lead_distances = dict.fromkeys(
            ("Camera host lead", "DC power lead", "Axis loom • common jacket"), math.inf
        )
        minimum = np.full(3, np.inf)
        maximum = np.full(3, -np.inf)
        cable_floor = math.inf
        cached = {}
        for item in deps.object_instances:
            obj = item.object
            if (
                not item.is_instance
                or obj.type not in {"MESH", "CURVE", "FONT"}
                or obj.hide_render
            ):
                continue
            key = obj.original.as_pointer()
            if key not in cached:
                mesh = obj.to_mesh()
                try:
                    xyz = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
                    mesh.vertices.foreach_get("co", xyz)
                    cached[key] = (xyz.reshape(-1, 3), None)
                finally:
                    obj.to_mesh_clear()
            xyz, faces = cached[key]
            if not len(xyz):
                continue
            mat = np.asarray(item.matrix_world)
            verts = xyz @ mat[:3, :3].T + mat[:3, 3]
            lo, hi = verts.min(axis=0), verts.max(axis=0)
            minimum, maximum = np.minimum(minimum, lo), np.maximum(maximum, hi)
            if obj.name == cable.name:
                cable_floor = min(cable_floor, float(lo[2]))
            if obj.name in exclude:
                continue
            # Axial bounds provide a conservative spatial filter before making a BVH.
            limits = np.maximum(0, np.maximum(lo - points, points - hi))
            cutoff = 25 if obj.name in lead_distances else min(best, 25)
            mask = np.linalg.norm(limits, axis=1) < cutoff
            if not mask.any():
                continue
            if faces is None:
                mesh = obj.to_mesh()
                try:
                    faces = [tuple(p.vertices) for p in mesh.polygons]
                finally:
                    obj.to_mesh_clear()
                cached[key] = (xyz, faces)
            tree = BVHTree.FromPolygons(verts, faces)
            for pt in points[mask]:
                _, _, _, distance = tree.find_nearest(pt)
                if obj.name in lead_distances and distance is not None:
                    lead_distances[obj.name] = min(lead_distances[obj.name], distance)
                if distance is not None and distance < best:
                    best, nearest = distance, obj.name
                    closest_point = pt
        if nearest is None:
            raise ValueError("Cable clearance search found no neighboring surfaces")
        loader_end = data["Local controller • moulded boot"]
        hub_end = data["Hub extension • moulded boot"]
        # Rod origins are their midpoints and +Z is their extrusion axis.
        for point, boot in ((points[0], loader_end), (points[-1], hub_end)):
            # Source objects can be excluded in the assembled view. Rods have
            # no parents and their local rigid transforms carry installed datums.
            local = boot.matrix_basis.inverted() @ Vector(point)
            zs = [v.co.z for v in boot.data.vertices]
            if (
                math.hypot(local.x, local.y) > 0.001
                or min(abs(local.z - min(zs)), abs(local.z - max(zs))) > 0.001
            ):
                raise ValueError(f"Centreline lost boot endpoint {boot.name}")
        # The keyed receptacle's axis and the plug's axis should coincide.
        hub = data["Desktop motion hub"]
        ext = data["EXT · peripheral bus jack"]
        entry = hub.matrix_basis @ ext.matrix_local
        plug = data["Hub extension • plug"]
        plug_space = plug.matrix_basis.inverted() @ entry.translation
        axis_dot = abs(
            entry.to_3x3()
            .col[2]
            .normalized()
            .dot(plug.matrix_basis.to_3x3().col[2].normalized())
        )
        if math.hypot(plug_space.x, plug_space.y) > 0.001 or axis_dot < 0.99999:
            raise ValueError("Hub plug and jack lost coaxial alignment")
        axial = [v.co.z for v in plug.data.vertices]
        if not min(axial) - 0.001 <= plug_space.z <= max(axial) + 0.001:
            raise ValueError("Hub connector face is outside axial plug engagement")
        if (
            not baseline
            and (entry.to_3x3().col[2].normalized() - Vector((0, 1, 0))).length > 0.001
        ):
            raise ValueError("EXT port must open toward the rear of the hub")
        clearance = best - jacket - step / 2
        if not baseline and (clearance <= 0 or cable_floor < -0.001 or bend <= jacket):
            raise ValueError(
                f"Invalid route: clearance {clearance:.3f} at {nearest}, bench {cable_floor:.4f}, bend R {bend:.2f}"
            )
        return {
            "hub_ext_jack_centre_xyz_mm": [round(n, 3) for n in entry.translation],
            "centreline_length_mm": round(length, 2),
            "minimum_sampled_centreline_bend_radius_mm": round(bend, 2),
            "lower_bound_jacket_clearance_mm": round(clearance, 3),
            "nearby_lead_clearance_lower_bounds_mm": {
                name: round(value - jacket - step / 2, 3)
                for name, value in lead_distances.items()
                if math.isfinite(value)
            },
            "nearest_sampled_neighbor": nearest,
            "nearest_centreline_sample_xyz_mm": closest_point.round(2).tolist(),
            "maximum_sample_step_mm": round(step, 4),
            "lowest_jacket_z_mm": round(cable_floor, 5),
            "installed_span_xyz_mm": (maximum - minimum).round(3).tolist(),
            "installed_min_xyz_mm": minimum.round(3).tolist(),
            "installed_max_xyz_mm": maximum.round(3).tolist(),
            "scope": "Frame 1 nominal route. The clearance bound covers the jacket against installed mesh, curve and text surfaces excluding its two attached boots. Connector seating and bend radius are geometric checks; cable specification and strain performance require bench verification.",
        }
    finally:
        scene.frame_set(frame)
        window.scene = old_scene
        window.view_layer = old_layer


if __name__ == "__main__":
    print(json.dumps(evaluate_route("--baseline" in sys.argv), indent=2))
