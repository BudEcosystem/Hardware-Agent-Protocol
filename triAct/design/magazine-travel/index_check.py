"""Continuous parked full-rack index using actual moving meshes, including the sixth slide."""

from pathlib import Path
import argparse
import json
import math
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from travel import SCENE, LIFT, GATE, sha, slide_path  # noqa: E402

Z0, Z1 = -15.0, 22.5

MATES = {
    ("Lift • linear bushing left", "Lift • guide left"),
    ("Lift • linear bushing right", "Lift • guide right"),
    ("Lift • threaded travel nut", "Lift • 2 mm lead screw"),
}


def entities(scene):
    scene.frame_set(164)
    graph = bpy.context.evaluated_depsgraph_get()
    cache, seen, parts = {}, set(), []
    for item in graph.object_instances:
        ob = item.object
        if not item.is_instance or ob.type not in ("MESH", "CURVE", "FONT") or ob.hide_render:
            continue
        m = np.asarray(item.matrix_world)
        key = ob.original.as_pointer(), m.tobytes()
        if key in seen:
            continue
        seen.add(key)
        v, f = slide_path.local_mesh(ob, cache)
        if not len(f):
            continue
        points = v @ m[:3, :3].T + m[:3, 3]
        parents = [q.name for q in slide_path.hierarchy(ob.original)]
        moving = LIFT in parents or "Specimen slide on stage" in parents
        parts.append(
            dict(
                name=ob.name,
                v=points,
                f=f,
                lo=points.min(0),
                hi=points.max(0),
                moving=moving,
                gate=GATE in parents,
                xy="Slide transfer X" in parents,
                tree=None,
            )
        )
    return parts


def tree(p):
    if p["tree"] is None:
        p["tree"] = BVHTree.FromPolygons(p["v"].tolist(), p["f"].tolist(), all_triangles=True)
    return p["tree"]


def contained(p, xyz):
    # The no-surface-crossing remaining case is initial containment of a connected
    # shell. Try a vertex from each connected component in the indexed mesh.
    vertices = p["v"]
    faces = p["f"]
    if "witnesses" not in p:
        component = list(range(len(vertices)))

        def root(i):
            while component[i] != i:
                component[i] = component[component[i]]
                i = component[i]
            return i

        for a, b, c in faces:
            a = root(a)
            component[root(b)] = a
            component[root(c)] = a
        p["witnesses"] = [i for i in range(len(vertices)) if root(i) == i]
    return vertices[p["witnesses"]] + xyz


def swept(p, z0, z1):
    cache = ("swept", z0, z1)
    if cache in p:
        return p[cache]
    v = p["v"]
    f = p["f"]
    n = len(v)
    edge = np.unique(np.sort(np.vstack((f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]])), axis=1), axis=0)
    # Front/back surfaces plus the ruled patch swept by every mesh edge,
    # including non-silhouette edges (also occupied points of the solid).
    a, b = edge.T
    polys = np.vstack(
        (f, f + n, np.column_stack((a, b, b + n)), np.column_stack((a, b + n, a + n)))
    )
    xyz = np.vstack((v + [0, 0, z0], v + [0, 0, z1]))
    p[cache] = BVHTree.FromPolygons(xyz.tolist(), polys.tolist(), all_triangles=True)
    return p[cache]


def box_intersects(p, q, z0=Z0, z1=Z1):
    return np.all(p["lo"] + [0, 0, z0] < q["hi"] - 0.00005) and np.all(
        p["hi"] + [0, 0, z1] > q["lo"] + 0.00005
    )


def check_sweep(p, q, z0=Z0, z1=Z1):
    # Crossings with the start and end mesh or swept mesh edges detect the first
    # surface contact unless a static vertex pierces the *interior* of a swept
    # triangle. Test every candidate fixed vertex's reverse Z segment for that case.
    if swept(p, z0, z1).overlap(tree(q)):
        return "swept surfaces"
    v = q["v"]
    select = np.all((v[:, :2] >= p["lo"][:2]) & (v[:, :2] <= p["hi"][:2]), axis=1)
    select &= (v[:, 2] >= p["lo"][2] + z0) & (v[:, 2] <= p["hi"][2] + z1)
    for pt in v[select]:
        hit = tree(p).ray_cast(Vector(pt - [0, 0, z0]), Vector((0, 0, -1)), z1 - z0)
        if hit[2] is not None:
            return "fixed point inside swept triangle"
    for pt in contained(p, np.array([0, 0, z0])):
        if np.all((q["lo"] < pt) & (pt < q["hi"])) and slide_path.contains_center(tree(q), pt, pt):
            return "moving component initially enclosed"
    for pt in contained(q, np.array([0, 0, 0])):
        start = pt - [0, 0, z0]
        if np.all((p["lo"] < start) & (start < p["hi"])) and slide_path.contains_center(
            tree(p), start, start
        ):
            return "fixed component initially enclosed"
    return None


def index():
    sc = bpy.data.scenes[SCENE]
    bpy.context.window.scene = sc
    parts = entities(sc)
    carry = [p for p in parts if p["moving"]]
    fixed = [p for p in parts if not p["moving"]]
    # Use the actual parked payload, glass below the gate and true jaw opening.
    poses = {
        n: list(bpy.data.objects[n].evaluated_get(bpy.context.evaluated_depsgraph_get()).location)
        for n in (
            "Slide transfer X",
            "Slide transfer Y",
            LIFT,
            GATE,
            "Specimen slide on stage",
            "Slide jaw near",
        )
    }
    assert (
        abs(poses["Slide transfer X"][0] + 174) < 1e-5
        and abs(poses["Slide transfer Y"][1] + 112) < 1e-5
    )
    assert abs(poses[GATE][2]) < 1e-6 and abs(poses[LIFT][2]) < 1e-6
    glass = next(p for p in carry if p["name"] == "Glass slide")
    assert np.allclose((glass["lo"] + glass["hi"]) / 2, [-80, -144, 156])
    stored = sum(o["name"].startswith("Stored slide ") for o in carry)
    assert stored == 5
    hits = []
    narrow = 0
    for p in carry:
        for q in fixed:
            if not box_intersects(p, q):
                continue
            narrow += 1
            if (p["name"], q["name"]) in MATES:
                continue  # Explicit bearing and thread checks are reported separately.
            # A full-turn screw is always contained by an axial cylinder, even between index flags.
            # Its polygonal swept envelope below is slightly oversized for all tool phases.
            test = q
            if q["name"] == "Lift • 2 mm lead screw":
                if "turn_envelope" not in q:
                    r = 2.75 / math.cos(math.pi / 96)
                    ctr = (q["hi"] + q["lo"]) / 2
                    xy = (
                        np.asarray(
                            [
                                (r * math.cos(a), r * math.sin(a))
                                for a in np.arange(96) * math.tau / 96
                            ]
                        )
                        + ctr[:2]
                    )
                    verts = np.vstack(
                        [np.column_stack((xy, np.full(96, z))) for z in (q["lo"][2], q["hi"][2])]
                    )
                    faces = []
                    for i in range(96):
                        j = (i + 1) % 96
                        faces.extend([(i, j, 96 + j), (i, 96 + j, 96 + i)])
                    for i in range(1, 95):
                        faces.extend([(0, i + 1, i), (96, 96 + i, 96 + i + 1)])
                    q["turn_envelope"] = dict(
                        v=verts, f=np.asarray(faces), tree=None, lo=verts.min(0), hi=verts.max(0)
                    )
                test = q["turn_envelope"]
            reason = check_sweep(p, test)
            if reason:
                hits.append({"moving": p["name"], "fixed": q["name"], "reason": reason})
    # Keep the helical contact phase, guide overlap and wrong-phase control
    # separate from the pure translation occupancy test above.
    by_name = {p["name"]: p for p in parts}
    nut, screw = by_name["Lift • threaded travel nut"], by_name["Lift • 2 mm lead screw"]
    xy_center = (screw["lo"][:2] + screw["hi"][:2]) / 2

    def test_thread(z, wrong=False):
        theta = -math.pi * z
        rot = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]])
        v = screw["v"].copy()
        v[:, :2] = (v[:, :2] - xy_center) @ rot.T + xy_center
        st = BVHTree.FromPolygons(v.tolist(), screw["f"].tolist(), all_triangles=True)
        w = nut["v"] + [0, 0, z + int(wrong)]
        nt = BVHTree.FromPolygons(w.tolist(), nut["f"].tolist(), all_triangles=True)
        return bool(st.overlap(nt))

    offsets = [(4 - i) * 7.5 for i in range(1, 7)]
    phases = sorted(set(float(x) for x in np.linspace(0, 2, 65)) | set(offsets))
    assert not any(test_thread(z) for z in phases), "Matched thread flank overlap"
    assert test_thread(0, True), "Half-lead mismatch went undetected"
    guides = {}
    for side in ("left", "right"):
        rod = by_name["Lift • guide " + side]
        bush = by_name["Lift • linear bushing " + side]
        center = (rod["lo"][:2] + rod["hi"][:2]) / 2
        nominal = (
            np.linalg.norm(bush["v"][:, :2] - center, axis=1).min()
            - np.linalg.norm(rod["v"][:, :2] - center, axis=1).max()
        )
        end_margin = min(bush["lo"][2] + Z0 - rod["lo"][2], rod["hi"][2] - (bush["hi"][2] + Z1))
        assert nominal > 0.049 and end_margin > 0
        guides[side] = {
            "nominal_radial_difference_mm": round(float(nominal), 4),
            "minimum_end_margin_mm": round(float(end_margin), 4),
        }
    nut_end = min(nut["lo"][2] + Z0 - screw["lo"][2], screw["hi"][2] - (nut["hi"][2] + Z1))
    assert nut_end > 0
    drive = {
        "lead_mm_per_rev": 2,
        "nut_engagement_mm": round(float(nut["hi"][2] - nut["lo"][2]), 4),
        "full_stroke_nut_end_margin_mm": round(float(nut_end), 4),
        "guide_engagement": guides,
        "phase_samples": len(phases),
        "one_pitch_step_mm": 0.03125,
        "half_lead_error_detected": True,
        "angles_rev": [-0.5 * z for z in offsets],
    }
    return dict(
        source_sha256=sha(bpy.data.filepath),
        park_frame=164,
        park_poses=poses,
        index_range_mm=[Z0, Z1],
        moving_parts=len(carry),
        fixed_parts=len(fixed),
        all_pairs=len(carry) * len(fixed),
        narrow_pairs=narrow,
        stowed_glass_count=stored + 1,
        mating_pairs=[list(x) for x in sorted(MATES)],
        intrusions=hits,
        drive=drive,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    opt = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    report = index()
    opt.out.write_text(json.dumps(report, indent=2) + "\n")
    print(
        "INDEX",
        report["moving_parts"],
        report["fixed_parts"],
        report["narrow_pairs"],
        report["intrusions"],
        flush=True,
    )
