"""Enclose all transfer/index motion conservatively against the fixed camera structures."""

import hashlib, json, sys
from pathlib import Path
import bpy
import numpy as np

D = Path(__file__).resolve().parent
DES = D.parents[1] / "design"
sys.path.insert(0, str(DES))
sys.path.insert(0, str(DES / "magazine-travel"))
from slide_path import animation, hierarchy, local_mesh, driver_envelope
from travel import LIFT, GATE, SCENE


def main():
    fit = json.loads((D / "review/station-fit.json").read_text())
    release = DES / "magazine-travel/review"
    source = release / "Registered-cassette.blend"
    certificate = json.loads((release / "registered-travel.json").read_text())
    assert (
        certificate["pass"]
        and certificate["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    )
    bpy.ops.wm.open_mainfile(filepath=str(source))
    sc = bpy.data.scenes[SCENE]
    bpy.context.window.scene = sc
    sc.frame_set(1)
    tree = bpy.context.evaluated_depsgraph_get()
    meshes = {}
    seen = set()
    curves = {}
    parts = []
    for item in tree.object_instances:
        q = item.object
        if not item.is_instance or q.type not in ("MESH", "CURVE", "FONT") or q.hide_render:
            continue
        parents = list(hierarchy(q.original))
        names = {ob.name for ob in parents}
        driven = any(ob.animation_data and ob.animation_data.drivers for ob in parents)
        moving = names.intersection(
            {LIFT, GATE, "Specimen slide on stage", "Slide transfer X", "Slide retainer flexure"}
        )
        if not moving and not driven:
            continue
        m = np.asarray(item.matrix_world)
        key = q.original.as_pointer(), m.tobytes()
        if key in seen:
            continue
        seen.add(key)
        v, f = local_mesh(q, meshes)
        if not len(f):
            continue
        w = v @ m[:3, :3].T + m[:3, 3]
        envelope = driver_envelope(q.original, w)
        lo, hi = envelope if envelope is not None else (w.min(0), w.max(0))
        for ob in parents:
            if not (ob.animation_data and ob.animation_data.action):
                continue
            assert not ob.parent or np.allclose(
                np.asarray(ob.parent.matrix_world)[:3, :3], np.eye(3)
            ), ob.name
            if ob.name not in curves:
                _, p = animation(ob)
                curves[ob.name] = (p.min((0, 1)), p.max((0, 1)))
            a, b = curves[ob.name]
            lo = lo + a
            hi = hi + b
        if LIFT in names or "Specimen slide on stage" in names:
            lo = lo + [0, 0, -15]
            hi = hi + [0, 0, 22.5]
        if GATE in names:
            hi = hi + [0, 0, 3.75]
        # Reserve 0.1 mm in all directions, including markings. Correlated axes may be anywhere in this superset.
        parts.append((q.name, lo - 0.1, hi + 0.1))
    rows = []
    for name, (lo, hi) in fit["hardware_bounds_mm"].items():

        def separation(other):
            _, a, b = other
            return float(np.linalg.norm(np.maximum(np.maximum(a - hi, lo - b), 0)))

        p = min(parts, key=separation)
        rows.append(
            dict(station_member=name, limiting_part=p[0], aabb_lower_bound_mm=separation(p))
        )
    out = dict(
        schema="triact.slide-identity-travel/1",
        baseline_sha256=certificate["source_sha256"],
        station_fit_sha256=hashlib.sha256((D / "review/station-fit.json").read_bytes()).hexdigest(),
        slots=[i["slot"] for i in certificate["slots"]],
        pitch_mm=certificate["pitch_mm"],
        lift_stroke_mm=[-15, 22.5],
        comb_stroke_mm=3.75,
        moving_parts=len(parts),
        checked_pairs=len(parts) * len(rows),
        smallest_clearance_lower_bound_mm=min(r["aabb_lower_bound_mm"] for r in rows),
        fixed_hardware=rows,
        method="Saved mesh AABBs enlarged for independent extrema of each full Bezier control polygon, full-turn driven bounds, rack stroke and 0.1 mm marking/tolerance. All six seated replacements share one stage datum. The complete independent-axis product contains the actual correlated paths.",
    )
    (D / "review/reader-travel.json").write_text(json.dumps(out, indent=2) + "\n")
    print(out)
    assert len(parts) > 20 and out["smallest_clearance_lower_bound_mm"] > 0


if __name__ == "__main__":
    main()
