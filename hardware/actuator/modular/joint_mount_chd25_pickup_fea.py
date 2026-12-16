"""Free socket compliance with its annular input seat fixed and a distributed mouth load."""

from hashlib import sha256
import json
import numpy as np
from joint_mount_chd25_layout import OUT
from joint_mount_chd_compliance import land
from kit import ROOT
from stiffness import mesh_body, solve_faces


def run():
    step = ROOT / "workcell/direct_access/mechanical/pickup.step"
    rows = []
    for size in [4, 2.8, 2, 1.4]:
        mesh, vol = mesh_body("pickup", size, step)
        fixed, area = land(mesh, 0, 48)
        mouth, face = land(mesh, 50, 6)
        assert 4500 < area < 6500 and 80 < face < 100
        row = solve_faces(
            mesh,
            vol,
            size,
            np.array([0, 0, 50]),
            fixed,
            area,
            mouth,
            face,
            young_mpa=71700,
            poisson=0.33,
        )
        C = np.asarray(row["compliance"])
        assert np.linalg.eigvalsh(C).min() > 0
        row["largest_mm_at_10n"] = float(10 * np.linalg.eigvalsh(C[:3, :3]).max())
        rows.append(row)
    (OUT / "pickup/socket-compliance.json").write_text(
        json.dumps(
            dict(
                step_sha256=sha256(step.read_bytes()).hexdigest(),
                assumed_young_mpa=71700,
                assumed_poisson=0.33,
                meshes=rows,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
