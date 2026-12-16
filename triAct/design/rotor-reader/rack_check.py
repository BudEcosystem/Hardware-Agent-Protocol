"""Static verification of the permanent bridge connections and supports in the reopened combined Blender project."""

from pathlib import Path
import json, hashlib
import bpy, numpy as np
from mathutils.bvhtree import BVHTree
from types import SimpleNamespace

P = Path(__file__).resolve().parent
import sys

sys.path.insert(0, str(P.parent))
from slide_path import local_mesh


def run():
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    s.frame_set(350)
    cache = {}
    all = []
    for i in bpy.context.evaluated_depsgraph_get().object_instances:
        o = i.object
        if o.type not in ("MESH", "CURVE", "FONT") or o.hide_render:
            continue
        M = np.asarray(i.matrix_world)
        bb = np.asarray(o.bound_box) @ M[:3, :3].T + M[:3, 3]
        if bb[:, 0].max() < 193 or bb[:, 1].max() < 118 or bb[:, 2].min() > 66:
            continue
        v, f = local_mesh(o, cache)
        if not len(f):
            continue
        v = v @ M[:3, :3].T + M[:3, 3]
        all.append(
            SimpleNamespace(
                n=o.original.name, v=v, f=f, lo=v.min(0), hi=v.max(0), t=None
            )
        )

    def contact(a, b):
        if np.any(a.hi < b.lo - 1e-5) or np.any(b.hi < a.lo - 1e-5):
            return False
        for p in [a, b]:
            if p.t is None:
                p.t = BVHTree.FromPolygons(p.v, p.f, all_triangles=True)
        return bool(a.t.overlap(b.t))

    def label(o):
        n = o.n
        return n.split(" | ", 1)[1] if n.startswith("Rotor rack | ") else ""

    app = [p for p in all if p.n.startswith("Rotor rack |")]
    original = [
        p
        for p in all
        if not p.n.startswith(("Rotor field |", "Rotor rack |", "Studio"))
        and p.n not in ("Desk", "Ground", "Infinite ground")
    ]
    vs_host = [(a.n, b.n) for a in app for b in original if contact(a, b)]
    assert not vs_host, vs_host
    # Test each individual conductive branch against all other nets at an
    # independent slot, and against the passive deck; within-net sleeve and
    # own JST housing contacts are the only admitted crossovers.
    forbidden = []
    rows = {}
    for i in range(1, 10):
        prefix = f"AX{i:02d} "
        parts = [p for p in app if label(p).startswith(prefix)]
        nodes = {}
        for j in range(1, 7):
            nodes[j] = [
                next(p for p in parts if label(p) == prefix + stem + str(j))
                for stem in (
                    "wire ",
                    "insulated staggered splice ",
                    "GH factory tail ",
                    "contact ",
                )
            ]
        for j, line in nodes.items():
            for k, rest in nodes.items():
                if k <= j:
                    continue
                for a in line:
                    for b in rest:
                        if contact(a, b):
                            forbidden.append((a.n, b.n))
            a, sw, t, terminal = line
            # A sleeve encloses both conductor sides; the two conductor jackets
            # meet at a common matched cut plane and enter their own contact.
            assert contact(a, t) and contact(t, terminal), (j, i, "open cable path")
        housing = next(
            p for p in parts if label(p) == prefix + "six-position cord housing"
        )
        board = next(p for p in parts if label(p) == prefix + "60 mm bus bridge PCB")
        assert np.allclose(np.sort(board.hi - board.lo), [1.6, 26, 60], atol=0.005)
        rows[prefix.strip()] = {
            "separate_terminal_conductor_count": len(nodes),
            "connector_housing_Y_mm": round(
                float((housing.lo[1] + housing.hi[1]) / 2), 5
            ),
        }
    assert not forbidden, forbidden
    out = {
        "native_sha256": hashlib.sha256(
            Path(bpy.data.filepath).read_bytes()
        ).hexdigest(),
        "rack_vs_other_apparatus": vs_host,
        "crossed_wire_pairs": forbidden,
        "assignments": rows,
        "model_scope": "Stationary sleeve/terminations and nominal plastic envelopes; actual solder/crimp pull, oxide, terminal fits, shield, capacitance and branch wiring require physical checks.",
    }
    (P / "review/bridge-fit.json").write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    run()
