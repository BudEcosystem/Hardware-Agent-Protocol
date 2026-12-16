"""Verify slide-transfer bearings and drives in the saved Blender review.

From triAct/design run:
    blender -b review/TriAct.blend --python-exit-code 1 -P xy_motion.py

The test temporarily overrides the carriage coordinates in memory. It writes
xy-motion.json next to the inspected blend file; it does not save the scene.
"""

import hashlib
import json
import math
from pathlib import Path
import tempfile

import bpy
from mathutils.bvhtree import BVHTree


def require(condition, message):
    if not condition:
        raise ValueError(message)


def geometry(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    transform = evaluated.matrix_world
    vertices = [transform @ v.co for v in mesh.vertices]
    polygons = [tuple(p.vertices) for p in mesh.polygons]
    evaluated.to_mesh_clear()
    bounds = [
        (min(v[i] for v in vertices), max(v[i] for v in vertices)) for i in range(3)
    ]
    return BVHTree.FromPolygons(vertices, polygons), bounds, vertices[0]


def surfaces_meet(a, b):
    if any(
        min(a1, b1) < max(a0, b0) - 0.0001 for (a0, a1), (b0, b1) in zip(a[1], b[1])
    ):
        return False
    if a[0].overlap(b[0]):
        return True
    # Each inspected part is one connected solid. With disjoint boundaries,
    # enclosure is possible only if its entire AABB is inside its counterpart.
    # This avoids treating a point far beyond the mouth of a bore as enclosed.
    for inner, outer in ((a, b), (b, a)):
        if all(
            a0 >= b0 - 0.0001 and a1 <= b1 + 0.0001
            for (a0, a1), (b0, b1) in zip(inner[1], outer[1])
        ):
            v = inner[2]
            loc, normal, index, _ = outer[0].find_nearest(v)
            if index is not None and (v - loc).dot(normal) < -0.0001:
                return True
    return False


def selected(col, *prefixes):
    result = []
    for prefix in prefixes:
        parts = [
            o for o in col.objects if o.type == "MESH" and o.name.startswith(prefix)
        ]
        require(parts, f"Missing {prefix}")
        result.extend(parts)
    return result


def inspect_pairs(cache, movers, obstacles, coordinate):
    for a in movers:
        for b in obstacles:
            if not surfaces_meet(cache[a], cache[b]):
                continue
            if a.name.startswith("X • belt clamp jaw") and b.name.startswith(
                "X • continuous timing belt"
            ):
                # This face contact is independently checked along the entire straight stroke.
                continue
            raise ValueError(f"Interference at {coordinate:.3f} mm: {a.name}, {b.name}")


def check_xy_travel(col):
    x = col.objects["Slide transfer X"]
    y = col.objects["Slide transfer Y"]
    nut = col.objects["Y • travelling nut"]
    screw = col.objects["Y • feed spindle"]
    pulley = col.objects["X • pulley land"]
    # The X drive and supports are bolted to the station. The Y-axis guideway
    # and spindle move in X but stay stationary with respect to the Y bearings.
    fixed_x = selected(
        col,
        "X drive",
        "X • hardened guide",
        "X • rail end support",
        "X • continuous timing belt",
        "X • axle journal",
        "X • pulley",
        "X • outboard mounting ear",
        "X • drive motor",
        "X • idler bearing cap",
        "Bridge •",
    )
    moving_x = selected(
        col,
        "X • sliding bearing",
        "X • linear carriage",
        "X • belt clamp",
        "Y • crossfeed spine",
        "Y • guide",
        "Y • spindle end bearing",
        "Y • spindle journal",
        "Y • drive cover",
        "Y • motor coupling",
    )
    moving_y = selected(col, "Y • sliding bearing", "Y • travelling nut", "Y • saddle")
    # Do not remove or edit any keyframe datablocks in the saved model.
    states = [
        (o, o.location.copy(), o.animation_data.action if o.animation_data else None)
        for o in (x, y)
    ]
    phase_driver = screw.animation_data.drivers.find("rotation_euler", index=1)
    require(phase_driver is not None, "Missing screw lead coupling")
    previous_mute = phase_driver.mute
    scene = bpy.context.scene
    original_frame = scene.frame_current
    try:
        for o, _, action in states:
            if action is not None:
                o.animation_data.action = None
            o.location = (0, 0, 0)
        bpy.context.view_layer.update()
        fx = {o: geometry(o) for o in fixed_x}
        lands = selected(col, "X • pulley land")
        require(len(lands) == 2, "X belt needs two pulleys")
        left, right = sorted(o.matrix_world.translation.x for o in lands)
        belt = col.objects["X • continuous timing belt"]
        belt_y = lands[0].matrix_world.translation.y
        belt_points = [belt.matrix_world @ v.co for v in belt.data.vertices]
        faces = sorted(
            {
                round(p.y, 3)
                for p in belt_points
                if abs(p.x - left) < 0.001 and p.y > belt_y
            }
        )
        require(
            len(faces) == 2, "Missing the tangent faces of the positive-Y belt land"
        )
        clamps = sorted(
            (geometry(o)[1] for o in selected(col, "X • belt clamp jaw")),
            key=lambda b: b[1],
        )
        require(
            len(clamps) == 2
            and abs(clamps[0][1][1] - faces[0]) < 0.001
            and abs(clamps[1][1][0] - faces[1]) < 0.001,
            "Both clamp jaws must touch the working belt land",
        )
        clamp_land_gap = min(min(j[0][0] - 174 - left, right - j[0][1]) for j in clamps)
        clamp_grip_height = min(
            min(j[2][1], fx[belt][1][2][1]) - max(j[2][0], fx[belt][1][2][0])
            for j in clamps
        )
        require(
            clamp_land_gap > 0 and clamp_grip_height > 3.8,
            "Clamp leaves the loaded straight land",
        )
        x_bush = selected(col, "X • sliding bearing")
        y_bush = selected(col, "Y • sliding bearing")
        x_support = selected(col, "X • rail end support")
        y_support = selected(col, "Y • guide end bearing")
        x_stops = [geometry(o)[1][0] for o in x_support]
        y_stops = [geometry(o)[1][1] for o in y_support]
        x_ext = geometry(col.objects["X • linear carriage"])[1][0]
        y_ext = geometry(col.objects["Y • saddle"])[1][1]
        # Continuous endpoint bounds: axis-parallel translation is monotonic
        # between end positions. Evaluate the complete swept body length.
        x_stop_gap = min(
            x_ext[0] - 174 - max(t[1] for t in x_stops if t[0] < -200),
            min(t[0] for t in x_stops if t[0] > -200) - x_ext[1],
        )
        y_stop_gap = min(
            y_ext[0] - 112 - max(t[1] for t in y_stops if t[0] < -100),
            min(t[0] for t in y_stops if t[0] > -100) - y_ext[1],
        )
        require(
            x_stop_gap >= 0.95 and y_stop_gap >= 1.95,
            "Carriage violates continuous hard-stop clearance",
        )

        def bore_margin(name, bush, rail, axis):
            # Inscribed circle of the actual polygon bore versus the guide's
            # circumscribed circle yields a conservative all-travel clearance.
            transverse = [i for i in range(3) if i != axis]
            guide = geometry(rail)[1]
            line = [(a + b) / 2 for a, b in guide]
            r = max(
                math.sqrt(
                    sum(
                        ((rail.matrix_world @ v.co)[i] - line[i]) ** 2
                        for i in transverse
                    )
                )
                for v in rail.data.vertices
            )
            p = bush.matrix_world.translation
            off = math.sqrt(sum((p[i] - line[i]) ** 2 for i in transverse))
            require(off < 0.001, f"{name} guide/bush axes are offset {off}")
            bore = min(
                math.sqrt(
                    sum(
                        (((bush.matrix_world @ v.co)[i]) - p[i]) ** 2
                        for i in transverse
                    )
                )
                for v in bush.data.vertices
            )
            gap = bore * math.cos(math.pi / 48) - r - off
            require(gap >= 0.10, f"{name} bearing radial clearance below 0.10 mm")
            return gap

        xb = min(
            bore_margin("X", b, r, 0)
            for b, r in zip(x_bush, selected(col, "X • hardened guide"))
        )
        yb = min(
            bore_margin("Y", b, r, 1)
            for b, r in zip(y_bush, selected(col, "Y • guide rail"))
        )
        moving_y_height = min(geometry(o)[1][2][0] for o in moving_y)
        fixed_x_height = max(cache[1][2][1] for cache in fx.values())
        require(moving_y_height - fixed_x_height > 5, "Y saddle can reach X drive in Z")
        for delta in range(-174, 1):
            x.location.x = delta
            bpy.context.view_layer.update()
            require(
                abs(pulley.rotation_euler.z + delta / 4.25) < 0.0001,
                "Pulley angle disagrees with pitch radius",
            )
            cache = {**fx, **{o: geometry(o) for o in moving_x}}
            inspect_pairs(cache, moving_x, fixed_x, delta)
        x.location.x = 0
        bpy.context.view_layer.update()
        mx = {o: geometry(o) for o in moving_x}
        for delta in range(-112, 1):
            y.location.y = delta
            bpy.context.view_layer.update()
            cache = {**mx, **{o: geometry(o) for o in moving_y}}
            inspect_pairs(cache, moving_y, moving_x, delta)
            require(
                abs(screw.rotation_euler.y - math.pi * delta) < 0.0001,
                "Lead-screw rotation does not match Y travel",
            )
        # Test 32 phases distributed across one full thread lead, then check
        # near each axial end. The two meshes have the actual mating profiles.
        phase_positions = [-2 * i / 32 for i in range(32)] + [-112, -111.875, -103.1]
        for delta in phase_positions:
            y.location.y = delta
            bpy.context.view_layer.update()
            require(
                not surfaces_meet(geometry(nut), geometry(screw)),
                f"Phase-dependent thread collision at {delta:.4f} mm",
            )
        # Rotate the screw by a deliberate half pitch without advancing the nut.
        y.location.y = 0
        bpy.context.view_layer.update()
        phase_driver.mute = True
        screw.rotation_euler.y = math.pi
        bpy.context.view_layer.update()
        require(
            surfaces_meet(geometry(nut), geometry(screw)),
            "Thread checker missed a deliberate phase error",
        )
    finally:
        phase_driver.mute = previous_mute
        for obj, position, action in states:
            obj.location = position
            if action is not None:
                obj.animation_data.action = action
        scene.frame_set(original_frame)
    return {
        "x_travel_mm": 174,
        "y_travel_mm": 112,
        "x_sampled_positions": 175,
        "y_sampled_positions": 113,
        "guide_radial_clearance_lower_bound_mm": {"x": round(xb, 3), "y": round(yb, 3)},
        "continuous_end_support_clearance_mm": {
            "x": round(x_stop_gap, 3),
            "y": round(y_stop_gap, 3),
        },
        "y_to_fixed_x_z_gap_mm": round(moving_y_height - fixed_x_height, 3),
        "belt_clamp_land_end_margin_mm": round(clamp_land_gap, 3),
        "belt_clamp_grip_height_mm": round(clamp_grip_height, 3),
        "screw_lead_mm": 2,
        "thread_mesh_positions_tested": len(phase_positions),
        "misphased_thread_detected": True,
        "scope": "The translation drives, guideways, saddle bodies and endpoint support geometry. Uniform guide/stop bounds are continuous; moving-hardware contact checks are sampled. The X belt is a smooth pitch envelope. Mechanical stiffness, tooth loads, motor capacity, gripper, magazine, glass and microscope clearances are separate.",
    }


def main():
    source = Path(bpy.data.filepath)
    require(source.is_file(), "Open the saved review .blend before running this audit")
    col = bpy.data.collections["Slide transfer station"]
    original = bpy.context.window.scene
    audit = bpy.data.scenes.new("Temporary XY inspection")
    audit.collection.children.link(col)
    bpy.context.window.scene = audit
    try:
        result = {
            "blend_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            **check_xy_travel(col),
        }
    finally:
        bpy.context.window.scene = original
        bpy.data.scenes.remove(audit)
    serialized = json.dumps(result, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", dir=source.parent, delete=False) as out:
        out.write(serialized)
    Path(out.name).replace(source.with_name("xy-motion.json"))
    print(serialized)


if __name__ == "__main__":
    main()
