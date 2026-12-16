"""Evaluate the slide cassette in an opened Blender review without saving changes.

blender -b review/TriAct.blend --python-exit-code 1 -P cassette_check.py
"""

import json
import math
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Geometry:
    """Retain local mesh points; resolve each moving object's current transform."""

    def __init__(self):
        self.parts = {}

    def part(self, obj):
        if obj not in self.parts:
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            try:
                points = np.empty(3 * len(mesh.vertices), dtype=np.float32)
                mesh.vertices.foreach_get("co", points)
                faces = [tuple(p.vertices) for p in mesh.polygons]
            finally:
                evaluated.to_mesh_clear()
            self.parts[obj] = points.reshape(-1, 3), faces
        return self.parts[obj]

    def vertices(self, obj):
        vertices, _ = self.part(obj)
        transform = np.asarray(obj.matrix_world)
        return vertices @ transform[:3, :3].T + transform[:3, 3]

    def bounds(self, obj):
        vertices = self.vertices(obj)
        return np.stack((vertices.min(axis=0), vertices.max(axis=0)))

    def tree(self, obj, shift=None):
        vertices = self.vertices(obj)
        if shift is not None:
            vertices += shift
        return BVHTree.FromPolygons(vertices, self.part(obj)[1])

    def flat(self, obj, z):
        vertices = self.vertices(obj)
        face = vertices[np.abs(vertices[:, 2] - z) < 0.0002]
        require(len(face) >= 3, f"{obj.name} has no bearing face at Z {z}")
        return np.stack((face.min(axis=0), face.max(axis=0)))


def docking_targets(loader):
    # The full head, insulator, drive housing, shuttles, fingers and pads.
    head = [
        o
        for o in loader.all_objects
        if o.type == "MESH" and o.name.startswith(("Jaw •", "Gripper •"))
    ]
    # Exclude the operating specimen. The other five slides, their labels,
    # bearings, carrier, magazine and comb hardware all move with lift Z.
    lift = loader.all_objects["Magazine Z indexing carriage"]
    cassette = [o for o in lift.children_recursive if o.type in {"MESH", "CURVE"}]
    require(len(head) >= 9 and len(cassette) > 60, "Incomplete gripper or cassette")
    return head, cassette


def head_clearance(geom, head, cassette, where, held_glass=None):
    low = math.inf
    collision_candidates = 0
    bounds = [(o, geom.bounds(o)) for o in cassette]
    for moving in head:
        box = geom.bounds(moving)
        for fixture, stationary in bounds:
            if fixture == held_glass and moving.name.startswith(
                "Jaw • compliant edge pad"
            ):
                continue
            gap = np.maximum(
                0, np.maximum(box[0] - stationary[1], stationary[0] - box[1])
            )
            if gap.any():
                low = min(low, float(np.linalg.norm(gap)))
                continue
            collision_candidates += 1
            require(
                not geom.tree(moving).overlap(geom.tree(fixture)),
                f"{where}: {moving.name} crosses {fixture.name}",
            )
            # A projected gap along any unit vector certifies a lower bound
            # even where the world-axis boxes overlap at a bevel.
            av, bv = geom.vertices(moving), geom.vertices(fixture)
            direction = np.array(
                [
                    (i, j, k)
                    for i in (-1, 0, 1)
                    for j in (-1, 0, 1)
                    for k in (-1, 0, 1)
                    if (i, j, k) != (0, 0, 0)
                ],
                dtype=float,
            )
            direction /= np.linalg.norm(direction, axis=1)[:, None]
            aproj, bproj = av @ direction.T, bv @ direction.T
            separation = max(0, float(np.max(bproj.min(axis=0) - aproj.max(axis=0))))
            low = min(low, separation)
    return low, collision_candidates


def slot_bearings(geom, loader, glass, slot):
    name = f"Slot {slot:02d}"
    obj = loader.all_objects
    b = geom.bounds(glass)
    z = b.mean(axis=0)[2]
    require(abs(z - 156) < 0.001, f"{name} missed the transfer plane")
    underside = geom.flat(glass, b[0, 2])
    bite = []
    vertical = []
    side_gap = []
    for sign, side in ((-1, "near"), (1, "far")):
        support = obj[f"{name} • {side} seat"]
        top = geom.bounds(support)[1, 2]
        require(abs(top - b[0, 2]) < 0.001, f"{name} misses {side} seat")
        face = geom.flat(support, top)
        overlap = np.minimum(underside[1], face[1]) - np.maximum(underside[0], face[0])
        require(
            overlap[0] > 47 and overlap[1] > 2.7,
            f"{name} lost its {side} bearing surface",
        )
        bite.append([round(float(v), 3) for v in overlap[:2]])
        cap = geom.bounds(obj[f"{name} • {side} upper rail"])
        vertical.append(cap[0, 2] - b[1, 2])
        cheek = geom.bounds(obj["Cassette • side guide" + ("" if sign < 0 else ".001")])
        side_gap.append((b[0, 1] - cheek[1, 1]) if sign < 0 else cheek[0, 1] - b[1, 1])
    require(
        max(abs(v - 0.65) for v in vertical) < 0.001
        and max(abs(v - 0.50) for v in side_gap) < 0.001,
        f"{name} lost its guide clearance",
    )
    tooth = obj[f"{name} • retaining tooth"]
    front_gap = b[0, 0] - geom.bounds(tooth)[1, 0]
    rear = obj["Cassette • distal stop"]
    rear_gap = geom.bounds(rear)[0, 0] - b[1, 0]
    require(
        abs(front_gap - 0.22) < 0.001 and abs(rear_gap - 0.40) < 0.001,
        f"{name} axial retention gap changed",
    )
    require(
        not geom.tree(glass).overlap(geom.tree(tooth)),
        name + " stowed tooth penetrates glass",
    )
    # A small attempted escape, even after using the maximum lateral and
    # vertical clearances, must strike the closed tooth. Positive control.
    for y in (-0.5, 0.5):
        require(
            geom.tree(glass, (-1.0, y, 0.65)).overlap(geom.tree(tooth)),
            name + " defeats closed retaining tooth",
        )
    return {
        "seat_flat_overlap_xy_mm": bite,
        "nominal_side_play_mm": 0.5,
        "upper_clearance_mm": 0.65,
        "front_stop_gap_mm": 0.22,
        "distal_stop_gap_mm": 0.4,
    }


def cx23_stock_cross_fit(geom, loader, glass):
    """Measure bare, aligned CX23T reference stock at the nominal closed slot."""
    objects = loader.all_objects
    near_stop = objects["Slot 04 • retaining tooth"]
    far_stop = objects["Cassette • distal stop"]
    left = objects["Cassette • side guide"]
    right = objects["Cassette • side guide.001"]
    seats = [geom.bounds(objects[f"Slot 04 • {s} seat"])[1, 2] for s in ("near", "far")]
    caps = [objects[f"Slot 04 • {s} upper rail"] for s in ("near", "far")]
    floor = max(seats)
    roof = min(geom.bounds(part)[0, 2] for part in caps)
    x0, x1 = geom.bounds(near_stop)[1, 0], geom.bounds(far_stop)[0, 0]
    y0, y1 = geom.bounds(left)[1, 1], geom.bounds(right)[0, 1]
    vertices = geom.vertices(glass)
    low, high = geom.bounds(glass)
    origin = (low + high) / 2
    unit_glass = (vertices - origin) / (high - low)
    faces = geom.part(glass)[1]
    restraints = [geom.tree(obj) for obj in (near_stop, far_stop, *caps)]

    def mm(value):
        # The Blender transform and vertex buffers can carry micron-scale residue.
        return round(float(value), 3) or 0.0

    require(
        abs(low[2] - floor) < 0.001, "Stock comparison requires seated reference glass"
    )
    require(
        not any(geom.tree(glass).overlap(r) for r in restraints),
        "Nominal glass crosses a reference restraint",
    )
    cases = []
    for t in (0.9, 1.0, 1.4):
        scaled = unit_glass * (76, 26, t) + (origin[0], origin[1], floor + t / 2)
        mesh = BVHTree.FromPolygons(scaled, faces)
        intersections = [bool(mesh.overlap(r)) for r in restraints]
        margin = [
            scaled[:, 0].min() - x0,
            x1 - scaled[:, 0].max(),
            scaled[:, 1].min() - y0,
            y1 - scaled[:, 1].max(),
            roof - scaled[:, 2].max(),
        ]
        # Zero nominal Y margin is a line-to-line fit. Coincident faces can
        # produce BVH hits from rounding; only negative gaps indicate intrusion.
        if min(margin) < -0.001 or any(intersections):
            verdict = "interference"
        elif min(margin) <= 0.001:
            verdict = "line_to_line"
        else:
            verdict = "nominally_clear"
        cases.append(
            {
                "glass_lwt_mm": [76, 26, t],
                "signed_gaps_mm": dict(
                    zip(
                        ("entry", "distal", "near_side", "far_side", "overhead"),
                        map(mm, margin),
                    )
                ),
                "mesh_intersections": {
                    "retaining_tooth": intersections[0],
                    "distal_stop": intersections[1],
                    "either_upper_rail": any(intersections[2:]),
                },
                "verdict": verdict,
            }
        )
    return {
        "source": "https://adobeassets.evidentscientific.com/content/dam/mis/cx23/manuals/AX9474_06_CX23T_E_Inst.pdf",
        "manual_section": "CX23T instructions, p. 10, Slide glass",
        "loaded_reference_glass_lwt_mm": [mm(n) for n in high - low],
        "closed_slot_lwh_mm": [mm(x1 - x0), mm(y1 - y0), mm(roof - floor)],
        "total_length_margin_mm": mm(x1 - x0 - 76),
        "cases": cases,
        "scope": "Frame 164, slot 04. Each case scales the evaluated reference glass mesh including its bevels, centres it at the original XY pose and seats its underside on the rails. Slide labels, coverslips and manufacturing tolerances are excluded. This is a cross-host comparison.",
    }


def check_cassette(scene, mounted, loader):
    """Both source collections must be included in the active scene/view layer."""
    obj = loader.all_objects
    lift = obj["Magazine Z indexing carriage"]
    gate = obj["Cassette • retaining comb"]
    slide = mounted.all_objects["Specimen slide on stage"]
    actual = mounted.all_objects["Glass slide"]
    screw = obj["Lift • 2 mm lead screw"]
    nut = obj["Lift • threaded travel nut"]
    head, cassette = docking_targets(loader)
    geom = Geometry()
    original_frame = scene.frame_current
    original_lift = lift.location.z
    offsets = []
    min_clear = math.inf
    tested_bvh = 0
    phases = []
    try:
        # Validate poses at all six heights with a full cassette. Simulate carrying
        # the deposited reference slide with its shelf; its on-screen animation
        # normally shows only slot 04. These temporary transforms are never saved.
        for slot in range(1, 7):
            scene.frame_set(164)
            dz = (4 - slot) * 7.5
            lift.location.z = dz
            slide.location.z = 156 + dz
            bpy.context.view_layer.update()
            require(abs(gate.location.z) < 0.001, "Comb did not close at deposit")
            glass = actual if slot == 4 else obj[f"Stored slide {slot:02d}"]
            evidence = slot_bearings(geom, loader, glass, slot)
            if slot == 4:
                stock_comparison = cx23_stock_cross_fit(geom, loader, actual)
            for side in ("left", "right"):
                rod = obj["Lift • guide " + side]
                bearing = obj["Lift • linear bushing " + side]
                r, b = geom.bounds(rod), geom.bounds(bearing)
                require(
                    r[0, 2] < b[0, 2] and r[1, 2] > b[1, 2],
                    side + " guide end escaped sleeve",
                )
                center = r.mean(axis=0)[:2]
                hole = np.linalg.norm(
                    geom.vertices(bearing)[:, :2] - center, axis=1
                ).min()
                radius = np.linalg.norm(
                    geom.vertices(rod)[:, :2] - center, axis=1
                ).max()
                require(
                    abs(hole - radius - 0.05) < 0.001
                    and abs(b[1, 2] - b[0, 2] - 14) < 0.001,
                    side + " guide bearing radial or axial engagement changed",
                )
                require(
                    not geom.tree(rod).overlap(geom.tree(bearing)),
                    side + " guide strikes bushing",
                )
            rod = geom.bounds(screw)
            thread = geom.bounds(nut)
            require(
                rod[0, 2] < thread[0, 2]
                and rod[1, 2] > thread[1, 2]
                and abs(thread[1, 2] - thread[0, 2] - 14) < 0.001,
                "Lead screw lost full nut engagement",
            )
            require(
                abs(screw.rotation_euler.z + math.pi * dz) < 0.001,
                "Lead screw angle does not track Z travel",
            )
            require(
                not geom.tree(screw).overlap(geom.tree(nut)),
                "Mismatched screw/nut thread phase",
            )
            phases.append(round(screw.rotation_euler.z / (2 * math.pi), 2))
            # Displace the nut 1 mm (half a lead) with the screw fixed; flanks
            # must then intersect, proving this check sees the actual helical drive.
            require(
                geom.tree(nut, (0, 0, 1)).overlap(geom.tree(screw)),
                "Thread-phase positive control failed",
            )
            floor = geom.bounds(obj["Cassette • removable floor"])[1, 2]
            nearest = geom.bounds(obj["Stored slide 01"])[0, 2] - floor
            require(
                nearest >= 1.19, "Lowest stored glass intersects the cassette floor"
            )
            # Open comb and dock with closed and open fingers at this indexed height.
            for frame in (130, 138):
                scene.frame_set(frame)
                lift.location.z = dz
                slide.location.z = 156 + dz
                bpy.context.view_layer.update()
                require(abs(gate.location.z - 3.75) < 0.001, "Comb failed to open")
                d, n = head_clearance(
                    geom,
                    head,
                    cassette,
                    f"slot {slot}, frame {frame}",
                    held_glass=glass if frame == 130 else None,
                )
                min_clear = min(min_clear, d)
                tested_bvh += n
            offsets.append({"slot": slot, "carriage_z_mm": dz, **evidence})
        # Check the plunger against its coil and the two nearby support bridges
        # while the programmed comb opens. Interpolated frames include both stops.
        lift.location.z = 0
        clearance_parts = [
            obj[n]
            for n in (
                "Comb actuator • fixed coil",
                "Comb actuator • clamp",
                "Comb guide • fixed support",
                "Comb guide • fixed support.001",
            )
        ]
        for frame in range(80, 91):
            scene.frame_set(frame)
            moving = geom.tree(obj["Comb actuator • plunger"])
            for fixed in clearance_parts:
                require(
                    not moving.overlap(geom.tree(fixed)),
                    f"Comb plunger intersects {fixed.name} at frame {frame}",
                )
        # Follow the actual, unmodified keyframes for the whole selected-slot path.
        lift.location.z = 0
        for frame in range(1, 313):
            scene.frame_set(frame)
            d, n = head_clearance(geom, head, cassette, f"slot 04 frame {frame}")
            min_clear = min(min_clear, d)
            tested_bvh += n
            glass = geom.tree(actual)
            for name in (
                "Slot 04 • retaining tooth",
                "Slot 04 • tooth return",
                "Comb • vertical spine",
            ):
                require(
                    not glass.overlap(geom.tree(obj[name])),
                    f"glass crosses latch at frame {frame}",
                )
    finally:
        lift.location.z = original_lift
        scene.frame_set(original_frame)
        bpy.context.view_layer.update()
    return {
        "index_poses": offsets,
        "cx23_stock_cross_fit": stock_comparison,
        "stroke_mm": 37.5,
        "lead_mm": 2.0,
        "screw_turns_from_slot04": phases,
        "guide_and_nut_full_axial_engagement_mm": 14,
        "guide_radial_clearance_mm": 0.05,
        "comb_open_travel_mm": 3.75,
        "lowest_glass_floor_clearance_mm": round(float(nearest), 3),
        "closed_gate_escape_positive_controls": 12,
        "wrong_screw_phase_positive_controls": 6,
        "head_path_sampled_frames": 312,
        "additional_indexed_docking_poses": 12,
        "comb_plunger_clearance_frames": 11,
        "minimum_head_to_cassette_certified_separation_mm": round(min_clear, 3),
        "overlapping_bounds_checked_by_bvh": tested_bvh,
        "scope": "Nominal mesh geometry at six commanded heights and the animated slot-04 path. No measured grip, damage tolerance, accuracy, drive load or vibration retention.",
    }


if __name__ == "__main__":
    library = bpy.data.scenes["Library · Editable components"]
    bpy.context.window.scene = library
    bpy.context.window.view_layer = library.view_layers["Installed system"]
    mounted = bpy.data.collections["Installed system"]
    loader = bpy.data.collections["Slide transfer station"]
    bpy.context.view_layer.layer_collection.children[loader.name].exclude = False
    bpy.context.view_layer.update()
    print(json.dumps(check_cassette(library, mounted, loader), indent=2))
