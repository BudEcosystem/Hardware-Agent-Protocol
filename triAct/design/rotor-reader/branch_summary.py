"""Separately quantify stand clearance and the tighter intentional fixed guide bores."""

from pathlib import Path
import json, sys, hashlib
import numpy as np
from world import World
from route import NAMES

P = Path(__file__).resolve().parent


def run(src):
    w = World(src)
    q = np.load(P / "cad/branches.npz")
    results = {}
    for i, owner in enumerate(NAMES, 1):
        k = f"AX{i:02d}"
        v = q[k]
        z = v[::2]
        spacing = np.linalg.norm(np.diff(z, axis=0), axis=1).max()

        def relevant(name, root):
            if name.startswith(
                ("Rotor field |", "Rotor rack | permanent cord support")
            ):
                return False
            if root == owner and (
                name.startswith("Rotor | core ")
                or name
                in (
                    "Rotor | Captured sensor cord grommet",
                    "Rotor | Sensor jacket inside cord grip",
                )
            ):
                return False
            return not name.startswith("Rotor rack | " + k + " wire ")

        f = w.index(v.min(0) - 9.0, v.max(0) + 9.0, relevant)
        d, near, ids = f.query(z)
        j = d.argmin()
        g = d[j] - 1.5 - 0.50 * spacing - 0.004
        assert g > 0.7, (k, g, f.names[ids[j]])
        results[k] = {
            "stand_and_apparatus_lower_mm": float(g),
            "stand_or_part": f.names[ids[j]],
            "closest_center_point": z[j].tolist(),
            "full_formed_length_mm": float(
                np.linalg.norm(np.diff(v, axis=0), axis=1).sum()
            ),
        }
    p = P / "review/Complete-workstation.blend"
    h = hashlib.sha256(p.read_bytes()).hexdigest()
    assert w.s["native_sha256"] == h
    (P / "review/stand-clearance.json").write_text(
        json.dumps(
            {
                "native_sha256": h,
                "frame": 350,
                "jacket_radius_mm": 1.50,
                "lower_bound": "Nearest true nominal assembled stand/rack mesh, less jacket radius, half sample spacing and 0.004 mm drawing discretization. The two intentional guide bores and the matching electrical and gland terminations are separately tested. Opposing jackets are checked by the field_wiring_check audit.",
                "axes": results,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
