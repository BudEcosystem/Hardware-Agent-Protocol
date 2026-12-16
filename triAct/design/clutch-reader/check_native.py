"""Reopen all nine heads, compare unchanged host geometry, measure true deck holes and export a fit witness."""

from pathlib import Path
from collections import Counter
import json
import hashlib
import sys
import bpy
import numpy as np
from mathutils import Vector

P = Path(__file__).resolve().parent
D = P.parent
sys.path.insert(0, str(P))
import geometry as g

sys.path.insert(0, str(D / "service-fit/workstation"))
import check as c

scenename = "Cabled Gemko field workstation"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def inv(parts):
    return Counter(
        (p.instance_root, p.name, p.local, p.matrix.astype("<f4").tobytes())
        for p in parts
        if p.name not in (g.DECK_NAME, g.FORK_NAME) and not p.name.startswith("CR | ")
    )


def local(p, m):
    return (p.xyz - m[:3, 3]) @ m[:3, :3]


def run(scratch):
    file = Path(bpy.data.filepath)
    bpy.context.window.scene = bpy.data.scenes[scenename]
    s = bpy.context.scene
    s.frame_set(350)
    parts, _ = c.gather()
    roots = {
        n: (
            n,
            np.array(
                o.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world
            ),
        )
        for n, o in c.stations().items()
    }
    proof = {}
    first = next(n for n in roots if n.startswith("Focus") and "fine" in n)
    _, m = roots[first]
    shapes = [p for p in parts if p.instance_root == first]
    encoded = {}
    for i, p in enumerate(shapes):
        encoded[f"v{i}"] = local(p, m)
        encoded[f"f{i}"] = p.faces
    np.savez_compressed(scratch / "core.npz", names=[p.name for p in shapes], **encoded)
    for st, (_, m) in roots.items():
        own = [p for p in parts if p.instance_root == st]
        sensors = [p for p in own if p.name.endswith("GP1S396HCPSF")]
        deck = next(p for p in own if p.name == g.DECK_NAME)
        assert len(sensors) == 2, st

        def ray(pt, vec):
            v = m[:3, 3] + m[:3, :3] @ pt
            direction = m[:3, :3] @ vec
            _, _, face, d = c.mounts.surface(deck).ray_cast(
                Vector(v), Vector(direction), 8.0
            )
            assert face is not None, (st, pt)
            return float(d)

        holes = []
        for x, y in g.FOOT_HOLES:
            radii = {
                str(z): ray([x, y, z], [1, 0, 0]) for z in (19.60, 19.90, 20.32, 21.10)
            }
            assert (
                abs(radii["19.6"] - 1.46) < 0.006
                and abs(radii["20.32"] - 0.86) < 0.006
                and abs(radii["21.1"] - 0.86) < 0.006
            ), radii
            holes.append(radii)
        proof[st] = {
            "physical_datum": m.tolist(),
            "head_count": len(sensors),
            "drilled_deck_radii_mm": holes,
        }
    before = inv(parts)
    del parts
    fit_scene = bpy.data.scenes["Clutch pickup | bench detail"]
    bpy.context.window.scene = fit_scene
    b = []
    for f, z in ((1, 0), (30, 1.175), (59, 2.35), (75, 2.35), (104, 1.175), (133, 0)):
        fit_scene.frame_set(f)
        fork = next(o for o in fit_scene.objects if o.get("pickup_part") == "CR01")
        val = float(
            fork.evaluated_get(
                bpy.context.evaluated_depsgraph_get()
            ).matrix_world.translation.z
        )
        assert abs(val - z) < 0.00002, (f, val, z)
        b.append([f, val])
    base = D / "integrated-stage/review/Workstation.blend"
    assert sha(base) == g.NATIVE_SHA
    bpy.ops.wm.open_mainfile(filepath=str(base))
    bpy.context.scene.frame_set(350)
    retained, _ = c.gather()
    assert before == inv(retained)
    out = {
        "native_sha256": sha(file),
        "donor_sha256": sha(base),
        "stations": proof,
        "exactly_retained_visible_mesh_instances": sum(before.values()),
        "bench_release_and_return_mm": b,
    }
    (P / "review/installed.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[sys.argv.index("--") + 1]))
