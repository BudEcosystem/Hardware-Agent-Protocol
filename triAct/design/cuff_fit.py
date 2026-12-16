"""Measure the replaceable TPU cuff and its target directly in a saved review."""

import math

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from cup_interface import Shape, require


TARGETS = {
    "Focus • fine": "Fine wheel",
    "Focus • coarse": "Coarse wheel",
    "Stage X": "Stage X • remote drive arbor",
    "Stage Y": "Stage Y • remote drive arbor",
    "Nosepiece index": "Turret • remote spindle",
    "Illumination level": "Lamp • remote spindle",
    "Aperture iris": "iris • drive stub",
    "Optical path selector": "beam selector • drive stub",
    "Condenser height": "Condenser height • 16 mm grip",
}
STATIONS = (2.20, 4.55, 6.90, 9.25)
SAMPLES = 720


def manifold(mesh):
    edges = {}
    graph = [set() for _ in mesh.vertices]
    for face in mesh.polygons:
        for a, b in face.edge_keys:
            edges[(a, b)] = edges.get((a, b), 0) + 1
            graph[a].add(b)
            graph[b].add(a)
    seen = {0}
    stack = [0]
    while stack:
        fresh = graph[stack.pop()] - seen
        stack.extend(fresh)
        seen.update(fresh)
    return len(seen) == len(mesh.vertices) and all(n == 2 for n in edges.values())


def radial_surface(tree, z, direction):
    _, _, index, r = tree.ray_cast(Vector((0, 0, z)), direction)
    require(index is not None, "No radial intersection in host/cuff section")
    return r


def cuff_shapes(col, kind, cuff=None):
    if cuff is None:
        cuffs = [o for o in col.all_objects if o.get("interface_role") == "grip cuff"]
        require(len(cuffs) == 1, f"Expected one removable cuff on {kind}")
        cuff = cuffs[0]
    body = col.all_objects[kind + " • integral keyed cup"]
    require(
        manifold(cuff.data) and manifold(body.data),
        f"{kind} cuff or rigid cup is not a single closed two-manifold",
    )
    keys = cuff.data.shape_keys.key_blocks
    free_key = keys["Free cuff"]
    gauge_key = keys["Seated on nominal peak envelope"]
    require(abs(gauge_key.value - 1) < 1e-6, "Installed cuff needs its seated geometry")
    faces = [tuple(p.vertices) for p in cuff.data.polygons]
    free = Shape(cuff.name, [v.co for v in free_key.data], faces)
    seated = Shape(cuff.name, [v.co for v in gauge_key.data], faces)
    housing = Shape(
        body.name,
        [v.co for v in body.data.vertices],
        [tuple(p.vertices) for p in body.data.polygons],
    )
    require(
        not free.intersects(housing) and not seated.intersects(housing),
        f"{kind} sleeve obstructed by rigid cup",
    )
    # Pulling out the undeflected bead or turning the external lugs directly
    # into the keyway flanks must meet solid material in the rigid cup.
    require(free.at(z=-1.4).intersects(housing), f"{kind} snap bead has no undercut")
    require(
        all(free.at(angle=a).intersects(housing) for a in (-8, 8)),
        f"{kind} external antirotation keys do not reach both flanks",
    )

    def rd(pts):
        return min(math.hypot(v[0], v[1]) for v in pts)

    evidence = {
        "free_rib_id_mm": round(2 * rd(free.verts), 3),
        "reference_gauge_id_mm": round(2 * rd(seated.verts), 3),
        "one_closed_cuff": True,
        "snap_bead_blocks_rigid_pull_mm": 1.4,
        "key_flanks_block_rigid_turn_deg": [-8, 8],
    }
    return free.tree, seated.tree, evidence


def measure(pod, mounted, roles):
    sizes = {
        "fine": pod,
        "coarse": bpy.data.collections["Cup.Coarse"],
        "small": bpy.data.collections["Cup.Small"],
    }
    profiles = {kind: cuff_shapes(col, kind) for kind, col in sizes.items()}
    fittings = {}
    for role, kind in roles.items():
        obj = mounted.all_objects[role]
        placement = obj.matrix_world.copy()
        if kind != "fine":
            placement = (
                placement
                @ obj.instance_collection.objects[
                    "Installed • " + kind + " cup"
                ].matrix_local
            )
        origin = placement @ Vector((0, 0, 6))
        prefix = TARGETS[role]
        targets = [
            o
            for o in mounted.all_objects
            if o.type == "MESH"
            and (o.name == prefix or o.name.startswith(prefix + "."))
        ]
        require(targets, f"No actual host geometry for {role}")
        # Coaxial focus controls appear on both sides of the model.
        host = min(targets, key=lambda o: (o.matrix_world.translation - origin).length)
        transform = placement.inverted_safe() @ host.matrix_world
        vertices = [transform @ v.co for v in host.data.vertices]
        crest = max(vertices, key=lambda v: math.hypot(v.x, v.y))
        start_angle = math.atan2(crest.y, crest.x)
        azimuths = (start_angle + math.tau * i / SAMPLES for i in range(SAMPLES))
        angles = [Vector((math.cos(a), math.sin(a), 0)) for a in azimuths]
        tree = BVHTree.FromPolygons(
            vertices,
            [tuple(p.vertices) for p in host.data.polygons],
        )
        free, seated, _ = profiles[kind]
        peaks = []
        fractions = []
        seated_gaps = []
        for z in STATIONS:
            distances = [radial_surface(tree, z, d) for d in angles]
            interference = [
                r - radial_surface(free, z, d) for r, d in zip(distances, angles)
            ]
            gap = [radial_surface(seated, z, d) - r for r, d in zip(distances, angles)]
            # At least one host peak under each quadrant must deform every rib.
            for start in range(0, SAMPLES, SAMPLES // 4):
                require(
                    max(interference[start : start + SAMPLES // 4]) > 0.20,
                    f"{role} cuff misses quadrant at axial station {z} mm",
                )
            peak = max(interference)
            require(
                0.22 <= peak <= 0.28 and min(gap) > -0.0002 and min(gap) < 0.025,
                f"{role} mismatch at z={z}: peak interference={peak}, seated gap={min(gap)}",
            )
            peaks.append(round(peak, 3))
            fractions.append(round(sum(d > 0.01 for d in interference) / SAMPLES, 3))
            seated_gaps.append(round(min(gap), 3))
        fittings[role] = {
            "host_mesh": host.name,
            "cup": kind,
            "peak_interference_mm_by_rib": peaks,
            "fraction_of_sampled_azimuths_with_interference_over_0.01_mm": fractions,
            "min_gauge_proxy_gap_mm_by_rib": seated_gaps,
        }
    require(set(fittings) == set(TARGETS), "Missing installed control")
    return {
        "cuffs": {k: v[2] for k, v in profiles.items()},
        "installed": fittings,
        "rib_stations_mm": list(STATIONS),
        "angles_per_rib": SAMPLES,
        "scope": "Radial sections of free cuffs and the actual nine modeled wheels or drive stubs. The seated shape uses a smooth peak gauge. The measurements express required deformation at nominal geometry; physical deformation, friction, grip torque, insertion force and tolerance remain unmeasured.",
    }
