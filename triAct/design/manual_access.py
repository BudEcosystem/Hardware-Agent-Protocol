"""Read-only access check: blender -b review/TriAct.blend -P manual_access.py

At frame 1, measure the clearance of spherical probe sweeps to evaluated
retrofit surfaces. Positive bounds subtract the probe radius and half the
sample spacing. Touching the target handwheel is intentional. Dimensions in mm.
"""

import json
import math

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def segment(a, b):
    count = max(1, math.ceil((b - a).length / 0.5))
    return [a.lerp(b, i / count) for i in range(count + 1)]


def bounds(points):
    return tuple(
        (min(p[i] for p in points), max(p[i] for p in points)) for i in range(3)
    )


def box_separation(a, b):
    return math.sqrt(
        sum(max(0, lo1 - hi2, lo2 - hi1) ** 2 for (lo1, hi1), (lo2, hi2) in zip(a, b))
    )


def minimum_gap(obstacles, centers, radius):
    area = bounds(centers)
    ordered = sorted(
        (
            (box_separation(area, obstacle["bbox"]), i)
            for i, obstacle in enumerate(obstacles)
        )
    )
    distance, closest = float("inf"), None
    for lower, index in ordered:
        if lower >= distance:
            break
        target = obstacles[index]
        if "tree" not in target:
            obj, matrix = target["object"], target["matrix"]
            mesh = obj.to_mesh()
            try:
                target["tree"] = (
                    BVHTree.FromPolygons(
                        [matrix @ v.co for v in mesh.vertices],
                        [p.vertices[:] for p in mesh.polygons],
                    )
                    if mesh.polygons
                    else None
                )
            finally:
                obj.to_mesh_clear()
        tree = target["tree"]
        if tree is None:
            continue
        for point in centers:
            _, _, face, measured = tree.find_nearest(point, distance)
            if face is not None and measured < distance:
                distance = measured
                closest = target["object"].name
    # Distance to a fixed surface is 1-Lipschitz along an arc. The polyline
    # segments use at most .5 mm spacing; the 2-degree test arc uses .63 mm.
    if distance <= radius:
        return {
            "probe_radius_mm": radius,
            "surface_intersection": True,
            "part": closest,
        }
    return {
        "probe_radius_mm": radius,
        "nearest_part": closest,
        "sampled_surface_gap_mm": round(distance - radius, 2),
        "conservative_gap_mm": round(distance - radius - 0.32, 2),
    }


def measure():
    scene = next(s for s in bpy.data.scenes if s.name.startswith("02 "))
    bpy.context.window.scene = scene
    scene.frame_set(1)
    graph = bpy.context.evaluated_depsgraph_get()
    wheel = next(
        inst.matrix_world.copy()
        for inst in graph.object_instances
        if inst.object.name == "Focus • fine"
    )
    wheel_origin = wheel.translation
    assert abs(wheel.to_3x3().col[2].normalized().x - 1) < 0.001, (
        "Update approach directions for the new focus axis"
    )
    eyes = []
    obstacles = []
    for inst in graph.object_instances:
        obj = inst.object
        matrix = inst.matrix_world.copy()
        if obj.name.startswith("Coated eye lens"):
            axis = matrix.to_3x3().col[2].normalized()
            face = matrix @ Vector((0, 0, max(v.co.z for v in obj.data.vertices)))
            eyes.append((face, axis))
        if not inst.is_instance or obj.type not in {"MESH", "CURVE", "FONT"}:
            continue
        collections = [col.name for col in obj.original.users_collection]
        native = any(
            col.startswith(("01 • Cast", "02 • Optics", "03 • Mechanical"))
            for col in collections
        )
        if native and not obj.name.startswith(
            ("USB camera", "Camera", "C mount", "Sensor housing")
        ):
            continue
        # All target-wheel subparts follow the same +X pod datum. Include its
        # stationary case, clutch and cable like every other obstacle.
        own_wheel = (
            obj.get("assembly_group") == "Manual"
            and (matrix.translation - wheel_origin).length < 58
            and matrix.to_3x3().col[2].normalized().dot(Vector((1, 0, 0))) > 0.999
        )
        if own_wheel:
            continue
        obstacles.append(
            {
                "object": obj.original.evaluated_get(graph),
                "matrix": matrix,
                "bbox": bounds([matrix @ Vector(c) for c in obj.bound_box]),
            }
        )
    assert len(eyes) == 2 and len(obstacles) > 100
    eyes.sort(key=lambda pair: pair[0].x)
    output = {}
    for side, (face, axis) in zip(("left", "right"), eyes):
        output[side + "_eyepiece"] = minimum_gap(
            obstacles, segment(face + axis * 12, face + axis * 92), 18
        )
    spacing = ((eyes[0][0] + 15 * eyes[0][1]) - (eyes[1][0] + 15 * eyes[1][1])).length
    axis_angle = math.degrees(eyes[0][1].angle(eyes[1][1]))
    output["modeled_axis_spacing_15mm_from_lenses_mm"] = round(spacing, 2)
    output["ocular_axis_divergence_degrees"] = round(axis_angle, 3)
    setting = bpy.data.objects["Binocular • common prism bridge"]["reference_ipd_mm"]
    if abs(spacing - setting) > 0.01 or axis_angle > 0.01:
        raise ValueError(
            "Binocular axes do not reproduce the parallel reference setting"
        )
    # Fine wheel's face is z=53.32 in pod-local coordinates at r=18.
    # Side approach seats an 8 mm radius pad, then rolls it round the face.
    pad = Vector((0, 18, 53.32 + 8))
    side = segment(wheel @ (pad + Vector((0, 0, 80))), wheel @ pad)
    arc = [
        wheel
        @ Vector(
            (18 * math.sin(math.radians(t)), 18 * math.cos(math.radians(t)), 61.32)
        )
        for t in range(0, 91, 2)
    ]
    output["fine_wheel_side_approach_80mm"] = minimum_gap(obstacles, side, 8)
    output["fine_wheel_face_sweep_90deg"] = minimum_gap(obstacles, arc, 8)
    # A different, straight front approach reaches the gripping edge at the
    # middle of the flutes. This is intentionally tested through the stage area.
    rim = wheel @ Vector((-28.03, 0, 51.0))
    front = segment(rim + Vector((0, -120, 0)), rim)
    output["fine_wheel_straight_front_approach_120mm"] = minimum_gap(
        obstacles, front, 8
    )
    return output


if __name__ == "__main__":
    print("Manual access, nominal installed pose\n" + json.dumps(measure(), indent=2))
