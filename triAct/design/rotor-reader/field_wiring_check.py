"""Check all nine simultaneous installed signal cable centre lines and relay-rack pairing on actual frames."""

import sys, json
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from world import World
from route import NAMES

P = Path(__file__).resolve().parent


def run(directory, fr):
    w = World(directory, fr)
    paths = np.load(P / "cad/branches.npz")
    out = {}
    shared = []
    for i, n in enumerate(NAMES, 1):
        key = f"AX{i:02}"
        q = paths[key]
        pos = [0.0, *np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
        pos = np.array(pos)

        # Every new jacket is tested separately against the other eight exact
        # centre lines (including fixed endpoint transitions). Skip only the
        # final branch's own six fan-out conductors and own grommet at their mating intervals.
        def keep(name, root):
            return not (
                name.startswith("Rotor field |")
                or (
                    name
                    in (
                        "Rotor | Sensor jacket inside cord grip",
                        "Rotor | Captured sensor cord grommet",
                    )
                    or name.startswith("Rotor | core ")
                )
                and root == n
                or name.startswith("Rotor rack | " + key + " wire ")
            )

        lo = q.min(0) - 7.0
        hi = q.max(0) + 7.0
        f = w.index(lo, hi, keep)
        sample = q[::2]
        ds = np.linalg.norm(np.diff(sample, axis=0), axis=1).max()
        d, cl, ix = f.query(sample)
        j = d.argmin()
        out[key] = {
            "name": n,
            "min_lower_mm": float(d[j] - 1.50 - ds / 2 - 0.004),
            "closest": f.names[ix[j]],
            "point": sample[j].tolist(),
            "max_spacing_mm": float(ds),
        }
        # Reinsert the deliberately mating parts beyond the local endpoint zones.
        if fr == 350:
            f2 = w.index(
                lo,
                hi,
                lambda name, root: (
                    name
                    in (
                        "Rotor | Sensor jacket inside cord grip",
                        "Rotor | Captured sensor cord grommet",
                    )
                    or name.startswith("Rotor | core ")
                )
                and root == n
                or name.startswith("Rotor rack | " + key + " wire "),
            )
            active = q[(pos > 3.0) & (pos < pos[-1] - 3.0)][::2]
            d2, _, _ = f2.query(active)
            out[key]["own_terminations_outside_3mm_seating_zones_mm"] = float(
                d2.min() - 1.50 - ds / 2 - 0.004
            )
        for ch, a in shared:
            dd = cKDTree(a).query(sample)[0].min()
            out[key].setdefault("independent_neighbour_lower_mm", {})[ch] = float(
                dd
                - 3.0
                - ds / 2
                - np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 2
                - 0.008
            )
        shared.append((key, sample))
        print(fr, key, out[key]["min_lower_mm"], out[key]["closest"], flush=True)
    (P / "review" / f"harness-{fr}.json").write_text(
        json.dumps(
            {"native_sha256": w.s["native_sha256"], "frame": fr, "axes": out},
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
