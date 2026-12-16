"""Measure positive keyed-collar engagement against the actual retained objective grips."""

import bpy, hashlib, json, math, sys
from pathlib import Path
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
out = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else P / "review"
results = {}
for name in ("4x", "10x", "40x"):
    grip = bpy.data.objects[name + " • grip"]
    cuff = bpy.data.objects[name + " | fluted witness collar"]
    A = grip.matrix_world

    def vertices(o):
        return [A.inverted() @ o.matrix_world @ v.co for v in o.data.vertices]

    g = BVHTree.FromPolygons(
        vertices(grip), [list(p.vertices) for p in grip.data.polygons]
    )
    v = vertices(cuff)
    f = [list(p.vertices) for p in cuff.data.polygons]

    def catch(a):
        rot = Matrix.Rotation(math.radians(a), 3, "Z")
        c = BVHTree.FromPolygons([rot @ p for p in v], f)
        return len(c.overlap(g))

    assert catch(0) == 0
    answer = []
    for sign in (-1, 1):
        lo = 0
        hi = 2.5
        assert catch(sign * hi) > 0
        for k in range(12):
            mid = (lo + hi) / 2
            if catch(sign * mid):
                hi = mid
            else:
                lo = mid
        answer.append(
            {
                "direction": sign,
                "last_clear_deg": lo,
                "first_intersection_deg": hi,
                "overlapping_face_pairs_at_2_5deg": catch(sign * 2.5),
            }
        )
    # Bound the arc displacement of all vane points under the loose-cuff backlash.
    vane = bpy.data.objects[name + " | encoded 0.8mm steel vane"]
    radmax = max(math.hypot(p.x, p.y) for p in vertices(vane))
    for row in answer:
        row["maximum_loose_vane_displacement_mm"] = (
            2 * radmax * math.sin(math.radians(row["first_intersection_deg"]) / 2)
        )
    results[name] = answer
j = {
    "model_sha256": hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    "stationary_grip_rotating_cuff": results,
    "scope": "positive geometric stop around objective axis with radial grub screw removed; the barrel itself remains registered at one turret station",
    "pass": True,
}
(out / "cuff-keying.json").write_text(json.dumps(j, indent=2) + "\n")
print(j)
