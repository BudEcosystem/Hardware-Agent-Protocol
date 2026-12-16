"""Measure actual native parts with FCL and cover the entire selector motion between samples."""

from pathlib import Path
import json
import sys
import fcl
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import geometry as g


class Part:
    def __init__(self, name, v, f):
        self.n = name
        self.v = v
        self.f = f
        self.lo = v.min(0)
        self.hi = v.max(0)
        model = fcl.BVHModel()
        model.beginModel(len(f), len(v))
        model.addSubModel(v, f.astype(np.int32))
        model.endModel()
        self.obj = fcl.CollisionObject(model)

    def move(self, delta):
        self.obj.setTranslation(np.array([0.0, 0.0, delta]))
        self.obj.computeAABB() if hasattr(self.obj, "computeAABB") else None


def boxgap(a, b, offset=0):
    d = np.array([0, 0, offset])
    return float(
        np.linalg.norm(np.maximum(0, np.maximum(a.lo + d - b.hi, b.lo - a.hi - d)))
    )


def gap(a, b):
    return float(
        fcl.distance(a.obj, b.obj, fcl.DistanceRequest(), fcl.DistanceResult())
    )


def field(a, static, offset=0):
    a.move(offset)
    best = 999.0
    who = ""
    contacts = []
    for b in sorted(static, key=lambda b: boxgap(a, b, offset)):
        lo = boxgap(a, b, offset)
        if lo > best + 1.0e-6:
            break
        d = gap(a, b)
        if d < 1e-5:
            contacts.append(b.n)
        if d < best:
            best = d
            who = b.n
    return max(0, best), who, contacts


def array(p):
    return {s: p[s] for s in p.files}


def run(scratch):
    data = np.load(scratch / "core.npz")
    idx = [
        Part(str(n), data["v" + str(i)], data["f" + str(i)])
        for i, n in enumerate(data["names"])
    ]
    deck = g.DECK_NAME
    fork = g.FORK_NAME
    changed = {p.n: p for p in idx if p.n.startswith("CR | ") or p.n == fork}
    rows = {}
    unexpected = {}
    matpairs = {
        "CR | Tapping bracket": {deck, "CR | Rigid sensor card"},
        "CR | Rigid sensor card": {
            "CR | Tapping bracket",
            "CR | Head screw 1",
            "CR | Head screw 2",
            "CR | ENG GP1S396HCPSF",
            "CR | REL GP1S396HCPSF",
        },
        "CR | ENG GP1S396HCPSF": {"CR | Rigid sensor card"},
        "CR | REL GP1S396HCPSF": {"CR | Rigid sensor card"},
        **{f"CR | Head screw {i}": {"CR | Rigid sensor card"} for i in (1, 2)},
        **{f"CR | Deck screw {i}": {deck} for i in (1, 2)},
    }
    smd_entries = {p.n for p in idx if p.n.startswith("CR | head U")}
    cardpads = smd_entries | {
        p.n for p in idx if p.n.startswith("CR | Pad ") and p.n.endswith("head")
    }
    matpairs["CR | Rigid sensor card"] |= cardpads
    for tag, ref in (("ENG", "U1"), ("REL", "U2")):
        matpairs[f"CR | {tag} GP1S396HCPSF"] |= {
            n for n in smd_entries if f"{ref} pad" in n
        }
    for i in (1, 2):
        matpairs["CR | Tapping bracket"] |= {
            f"CR | Deck screw {i}",
            f"CR | Head screw {i}",
        }
        matpairs[f"CR | Deck screw {i}"].add("CR | Tapping bracket")
        matpairs[f"CR | Head screw {i}"].add("CR | Tapping bracket")
    for name, q in changed.items():
        if name == fork or name not in matpairs:
            continue
        candidates = [p for p in idx if p is not q and not p.n.startswith("CR | Wire")]
        allowed = matpairs[name]
        d, n, hits = field(q, [p for p in candidates if p.n not in allowed])
        rows[name] = {
            "closest_non_mating": n,
            "gap_mm": d,
            "mating_contacts": [
                p.n
                for p in candidates
                if p.n in allowed and boxgap(q, p) < 0.001 and gap(q, p) < 1e-5
            ],
        }
        if hits:
            unexpected[name] = hits
    # The sensing extension, rather than the inherited fork/drive, has no moving mates.
    # Cut the fixed root face back to the original y=1.17 stem side for the test.
    mesh = np.load(P / "cad/extension.npz")
    vane = Part("Integral optical vane and root", mesh["v"], mesh["f"])
    # Conservatively reserve half the maximum native axial sampling increment everywhere.
    separated = [p for p in idx if p.n != fork]
    st = []
    for offset in np.linspace(-0.20, g.STROKE + 0.20, 112):
        d, n, hits = field(vane, separated, float(offset))
        st.append((d, n, float(offset)))
        if hits:
            unexpected[f"lift_{offset:.3f}"] = hits
    tight = min(st)
    out = {
        "native_sha256": json.loads((P / "review/installed.json").read_text())[
            "native_sha256"
        ],
        "core_evaluated_mesh_instances": len(idx),
        "functional_fixed": rows,
        "unexpected": unexpected,
        "swept_extension": {
            "native_axial_test_mm": [-0.20, g.STROKE + 0.20],
            "samples": 112,
            "sample_minimum_mm": tight[0],
            "neighbor": tight[1],
            "sample_position_mm": tight[2],
            "continuous_lower_mm": tight[0] - (g.STROKE + 0.40) / 222,
        },
        "scope": "Surface distances on the reopened common cartridge at the chosen station; 9× placement and host identity are asserted in installed.json.",
    }
    (P / "review/clearance.json").write_text(json.dumps(out, indent=2) + "\n")
    print(out["unexpected"], out["swept_extension"], flush=True)
    assert not unexpected, (unexpected, out["swept_extension"])


if __name__ == "__main__":
    run(Path(sys.argv[1]))
