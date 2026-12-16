"""Solve adapter stiffness at the measured size-25 seat locations from the STEP files."""

from hashlib import sha256
import json
import sys

import numpy as np

from joint_mount_chd25_layout import OUT
from joint_mount_chd_compliance import land
from stiffness import mesh_body, solve_faces


def solve(part):
    carrier = part == "stator-carrier"
    if not carrier and part != "rotor-adapter":
        raise ValueError("unknown CHD-25 adapter")
    path = OUT / (part + ".step")
    rows = []
    for size in (5, 3.5, 2.5, 1.8):
        mesh, volume = mesh_body(part, size, path)
        w0, a0 = land(mesh, 107 if carrier else 137, 77 if carrier else 23)
        z = 132 if carrier else 160
        w1, a1 = land(mesh, z, 45 if carrier else 48)
        assert (
            (650 < a0 < 850 and 2350 < a1 < 2830)
            if carrier
            else (1100 < a0 < 1440 and 4800 < a1 < 5650)
        ), (a0, a1)
        row = solve_faces(mesh, volume, size, np.array([0, 0, z]), w0, a0, w1, a1)
        C = np.asarray(row["compliance"])
        assert np.linalg.eigvalsh(C).min() > 0
        row["torsion_nm_rad"] = 0.001 / C[5, 5]
        row["tilt_nm_rad"] = 0.001 / np.linalg.eigvalsh(C[3:5, 3:5]).max()
        rows.append(row)
        print(part, size, a0, a1, row["tilt_nm_rad"], flush=True)
    (OUT / (part + "-fea.json")).write_text(
        json.dumps(
            dict(step_sha256=sha256(path.read_bytes()).hexdigest(), results=rows),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    solve(sys.argv[1])
