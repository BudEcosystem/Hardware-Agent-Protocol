"""Reopened direct-shaft rotation, complete lift, positional datums and fixed-part contact survey."""

from pathlib import Path
import sys, json, hashlib
import numpy as np
from scipy.spatial import ConvexHull

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / "clutch-reader"))
from fit import Part, gap, boxgap


def vol_approx(x, y, r, z0, z1):
    n = 192
    ang = np.arange(n) * 2 * np.pi / n
    rr = r / np.cos(np.pi / n)
    v = np.array(
        [[x + rr * np.cos(t), y + rr * np.sin(t), z] for z in (z0, z1) for t in ang]
    )
    f = ConvexHull(v).simplices
    return Part("Full-turn motor reference envelope", v, f)


def get(q):
    return [
        Part(str(name), q["v" + str(i)], q["f" + str(i)])
        for i, name in enumerate(q["names"])
    ]


def near(a, others):
    best = [1000.0, ""]
    for b in sorted(others, key=lambda p: boxgap(a, p)):
        if boxgap(a, b) > best[0] + 1e-6:
            break
        d = gap(a, b)
        if d < best[0]:
            best = [d, b.n]
    return best


def run(root):
    R = {}
    bad = []
    donor = get(np.load(root / "donor-core.npz"))
    nom = vol_approx(-15.5, 0, 3.78, 20.645, 22.775)
    old = near(
        nom, [p for p in donor if p.n == "Cartridge | Seat with four-way lead comb"]
    )
    assert old[0] < 1e-5
    for path in sorted(root.glob("core-*.npz")):
        q = np.load(path)
        bodies = get(q)
        lookup = {b.n: b for b in bodies}
        additions = [b for b in bodies if b.n.startswith("Rotor |")]
        gear = lookup["Service | 17T steel split pinion"]
        motor = lookup["Selected winding / variable shaft"]
        labels = json.loads((P / "cad/parts.json").read_text())
        rot = {
            "Rotor | " + r["label"] for r in labels.values() if r["group"] == "rotor"
        }
        fixed = [b for b in bodies if b.n not in rot and b != motor]
        clear = near(nom, fixed)
        actual = next(
            b for b in bodies if b.n == "Rotor | Four-pocket keyed rotor carrier"
        )
        center = (actual.lo + actual.hi) / 2
        # For non-zero drive phase the positive union still rotates about the original motor centre.
        assert np.linalg.norm(center[:2] - [-15.5, 0]) < 0.1, (path, center)
        contacts = []
        for a in additions:
            for b in bodies:
                if a is b or (b.n.startswith("Rotor |") and a.n >= b.n):
                    continue
                if boxgap(a, b) > 1e-4:
                    continue
                dd = gap(a, b)
                if dd < 1e-5:
                    contacts.append((a.n, b.n))
        R[path.stem] = {
            "all_rotor_phases_to_fixed_nominal_mm": clear,
            "contact_pairs_at_pose": contacts,
            "direct_motor_shaft_end_local_z_mm": float(motor.lo[2]),
            "pinion_lower_z_mm": float(gear.lo[2]),
            "actual_keeper_and_rotor_z": nom.lo[2:].tolist() + nom.hi[2:].tolist(),
        }
        print(path.stem, "MIN", clear, "contacts", len(contacts), flush=True)
    r = {
        "native_sha256": hashlib.sha256(
            (P / "review/Rotor-workstation.blend").read_bytes()
        ).hexdigest(),
        "original_deck_would_hit_rotor": old,
        "cartridges": R,
    }
    (P / "review/fit.json").write_text(
        json.dumps(r, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
