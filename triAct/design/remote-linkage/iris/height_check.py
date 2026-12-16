"""Couple the finished AX07 force path to the AX09 carrier and verify its geometric consequences."""

from pathlib import Path
import json
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
D = P.parents[1]
sys.path[:0] = [
    str(P),
    str(D / "service-fit/workstation"),
    str(D / "magazine-travel"),
    str(D),
]
import build
import check
import height_path
from index_check import box_intersects, check_sweep


def solid(p, v=None):
    v = p.xyz if v is None else v
    return dict(name=p.name, v=v, f=p.faces, lo=v.min(0), hi=v.max(0), tree=None)


def upper_envelope():
    build.height(0)
    build.pose(0)
    parts, _ = check.gather()
    lift = bpy.data.objects[build.PREFIX + "condenser Z"]

    def carried(o):
        while o:
            if o == lift:
                return True
            o = o.parent
        return False

    mobile = {
        p.name: p
        for p in parts
        if (obj := bpy.data.objects.get(p.name)) and carried(obj)
    }
    assert set(
        (
            "Abbe condenser",
            "Condenser carrier",
            "Condenser top lens",
            "Condenser • removable carrier arm",
            "Aperture iris lever",
            "Aperture lever tip",
        )
    ) <= set(mobile)
    assert len(mobile) >= 20
    old_mates = {
        ("Condenser carrier", "Substage • rack-pinion carrier"),
        ("Condenser carrier", "Condenser • slideway"),
        ("Abbe condenser", "Condenser • slideway"),
        ("Condenser • removable carrier arm", "Substage • rack-pinion carrier"),
        ("Condenser • removable carrier arm", "Condenser • slideway"),
    }
    cables = {
        build.PREFIX + k
        for k in (
            "Fixed 2 mm sheath with 1.04 mm lumen",
            "Continuous 0.8128 mm inner core",
        )
    }
    host = [p for p in parts if p.name not in mobile and p.name not in cables]
    obstacles = [
        solid(p)
        for p in host
        if np.all(p.low < np.array([70, 21, 155]))
        and np.all(p.high > np.array([-39, -72, 74]))
    ]
    lo = np.array([w["lo"] for w in obstacles])
    hi = np.array([w["hi"] for w in obstacles])
    seen = set()
    count = 0
    hits = {}
    dynamic = {
        n: np.linalg.inv(p.matrix)
        for n, p in mobile.items()
        if bpy.data.objects[n].parent != lift or n.endswith("translating end wire")
    }
    for q in np.linspace(-40, 40, 41):
        build.pose(float(q))
        for n, p in mobile.items():
            if q != -40 and n not in dynamic:
                continue
            if n in dynamic:
                m = np.array(bpy.data.objects[n].matrix_world) @ dynamic[n]
                w = p.xyz @ m[:3, :3].T + m[:3, 3]
            else:
                w = p.xyz
            a = solid(p, w)
            for i in np.flatnonzero(
                np.all(lo < a["hi"] + [0, 0, 2], axis=1)
                & np.all(hi > a["lo"] - [0, 0, 2], axis=1)
            ):
                b = obstacles[i]
                k = (n, b["name"])
                if not box_intersects(a, b, -2, 2):
                    continue
                count += 1
                if k in old_mates:
                    seen.add(k)
                    continue
                res = check_sweep(a, b, -2.0, 2.0)
                if res:
                    hits.setdefault(k, (float(q), res))
    assert not hits, hits
    # The commercial optics, in their schematic mount, have internal shared volumes in the source.
    return (
        parts,
        host,
        dict(
            full_height_mm=[-2.0, 2.0],
            iris_sample_interval_deg=2,
            iris_samples=41,
            vertical_sweep="start/end triangles, swept edges, fixed-vertex reverse trajectories and enclosure",
            moving_bodies=sorted(mobile),
            narrowphase_calls=count,
            original_internal_rack_interfaces=sorted(seen),
            introduced_intersections=[],
        ),
    )


def cable(parts, host):
    lo = np.min(height_path.BASE, axis=(0, 1)) - [7, 7, 7]
    hi = np.max(height_path.BASE, axis=(0, 1)) + [7, 7, 7]
    near = [
        p
        for p in host
        if not p.name.startswith(build.PREFIX)
        and np.all(p.low <= hi)
        and np.all(p.high >= lo)
    ]
    vs = []
    faces = []
    start = 0
    face_ends = []
    for a in near:
        vs.extend(a.xyz.tolist())
        faces.extend((a.faces + start).tolist())
        start += len(a.xyz)
        face_ends.append(len(faces))
    bvh = BVHTree.FromPolygons(vs, faces, all_triangles=True)
    reference = height_path.length(height_path.BASE)
    stats = []
    gap = 100.0
    witness = None
    model_error = 0
    for h in np.linspace(-2.0, 2.0, 41):
        path = height_path.native_path(h)
        build.height(float(h))
        # Check each native shape-key center, averaging the outer ring vertices.
        o = bpy.data.objects[
            build.PREFIX + "Fixed 2 mm sheath with 1.04 mm lumen"
        ].evaluated_get(bpy.context.evaluated_depsgraph_get())
        verts = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
        o.data.vertices.foreach_get("co", verts)
        rings = verts.reshape(401, 48, 3)[:, :24].mean(1)
        nodes = np.array([list(v) for v in build.path_points(path)])
        model_error = max(
            model_error, float(np.linalg.norm(rings - nodes, axis=1).max())
        )
        rmin = 1e9
        for seg in path:
            n = 600
            t = np.linspace(0.0, 1.0, n + 1)[:, None]
            u = 1 - t
            pts = (
                u**3 * seg[0]
                + 3 * u * u * t * seg[1]
                + 3 * u * t * t * seg[2]
                + t**3 * seg[3]
            )
            dv = 3 * (
                u * u * (seg[1] - seg[0])
                + 2 * u * t * (seg[2] - seg[1])
                + t * t * (seg[3] - seg[2])
            )
            dd = 6 * (
                u * (seg[2] - 2 * seg[1] + seg[0]) + t * (seg[3] - 2 * seg[2] + seg[1])
            )
            rmin = min(
                rmin,
                float(
                    np.min(
                        np.linalg.norm(dv, axis=1) ** 3
                        / np.maximum(np.linalg.norm(np.cross(dv, dd), axis=1), 1e-10)
                    )
                ),
            )
            # Half the arc-length bound of an interval, plus half-height station travel.
            # All Bezier control offsets are <= 2 mm between neutral and either endpoint.
            shiftrate = max(
                np.max(
                    np.linalg.norm(height_path.matched(a) - height_path.BASE, axis=2)
                )
                / abs(a)
                for a in (-2, 2)
            )
            chord_error = (
                6
                * max(
                    np.linalg.norm(seg[2] - 2 * seg[1] + seg[0]),
                    np.linalg.norm(seg[3] - 2 * seg[2] + seg[1]),
                )
                / (8 * 100**2)
            )
            pad = (
                1
                + chord_error
                + 1.5 * np.linalg.norm(np.diff(seg, axis=0), axis=1).max() / n
                + 0.05 * shiftrate
            )
            for v in pts:
                _, _, f, d = bvh.find_nearest(Vector(v), min(9, gap + pad + 0.1))
                if f is not None and d - pad < gap:
                    gap = d - pad
                    witness = dict(
                        height=float(h),
                        host=near[np.searchsorted(face_ends, f, side="right")].name,
                        point_mm=v.tolist(),
                    )
        stats.append(
            dict(
                height_mm=float(h),
                housing_length_mm=height_path.length(path),
                differential_mm=height_path.length(path) - reference,
                min_curve_radius_mm=rmin,
                peak_nominal_core_strain_percent=0.8128 / (2 * rmin) * 100,
            )
        )
    maxdelta = max(abs(v["differential_mm"]) for v in stats)
    assert model_error < 0.001 and maxdelta < 0.025 and gap > 0.1, (
        model_error,
        maxdelta,
        gap,
        witness,
    )
    return dict(
        heights=stats,
        neutral_housing_length_mm=reference,
        largest_sampled_length_change_mm=maxdelta,
        centerline_shape_key_max_error_mm=model_error,
        min_continuous_host_clearance_mm=gap,
        clearance_witness=witness,
        limit="Inextensible end-matched shape family; shape keys linear between solved endpoints. 0.1 mm height stations, 600 parametric subdivisions per cubic. No binding/load, real strain, cable adjustment or optical exposure was measured.",
    )


if __name__ == "__main__":
    parts, host, rigid = upper_envelope()
    report = dict(
        rigid=rigid,
        sheath=cable(parts, host),
        native_sha256=check.sha(Path(bpy.data.filepath)),
        passed=True,
    )
    (P / "review/coupled-height.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PASS", report["sheath"]["min_continuous_host_clearance_mm"], flush=True)
