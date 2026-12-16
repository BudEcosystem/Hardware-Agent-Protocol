"""Check the entire glass interior against hard faces, including the original cassette shell."""

from pathlib import Path
import json, hashlib, sys
import bpy, numpy as np
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[1]))
from slide_path import local_mesh


def run():
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    identities = {
        o.name: o
        for o in bpy.data.objects
        if o.name.startswith(
            (
                "Cassette | printable shell",
                "Slide register •",
                "Stage register •",
                "Stage holder • sprung jaw",
                "Dock | near /",
                "Dock | far /",
                "Dock | heel /",
            )
        )
    }
    specimen = bpy.data.objects["Glass slide"]
    shrink = 0.01
    vcache = {}
    trees = {}
    hits = {}
    for fr in range(1, 313):
        s.frame_set(fr)
        g = bpy.context.evaluated_depsgraph_get()
        so = specimen.evaluated_get(g)
        mat = np.asarray(so.matrix_world)
        v, f = local_mesh(so, vcache)
        l, h = v.min(0), v.max(0)
        mid = (l + h) / 2
        scaled = mid + (v - mid) * (1.0 - (2 * shrink) / (h - l))
        vw = scaled @ mat[:3, :3].T + mat[:3, 3]
        tight = BVHTree.FromPolygons(vw, f, all_triangles=True)
        sl, sh = vw.min(0), vw.max(0)
        for n, o in identities.items():
            q = o.evaluated_get(g)
            m = np.asarray(q.matrix_world)
            b = np.asarray(q.bound_box) @ m[:3, :3].T + m[:3, 3]
            if np.any(b.min(0) > sh) or np.any(b.max(0) < sl):
                continue
            morph = bool(q.data.shape_keys)
            key = (n, m.tobytes(), q.data.shape_keys.key_blocks[1].value if morph else None)
            if key not in trees:
                w, t = local_mesh(q, {} if morph else vcache)
                trees[key] = BVHTree.FromPolygons(w @ m[:3, :3].T + m[:3, 3], t, all_triangles=True)
            if tight.overlap(trees[key]):
                hits.setdefault(n, []).append(fr)
    result = dict(
        native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
        frames=312,
        contracted_glass_per_face_mm=shrink,
        checked_solids=sorted(identities),
        surface_intersections=hits,
        scope="All integer poses of returned slot-04 animation. An isotropic 0.010-mm contraction distinguishes intended tangency at supports, rails and the magazine stop from overlap in the glass interior; smaller/sharp-corner transients require physical acceptance.",
    )
    (P / "review/glass.json").write_text(json.dumps(result, indent=2) + "\n")
    print("GLASS", hits, flush=True)
    assert not hits


run()
