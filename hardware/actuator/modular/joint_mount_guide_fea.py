"""FE stiffness of the guide yoke under distributed seat load, fixed at its back face."""

from hashlib import sha256
import json

import numpy as np
from scipy.sparse.linalg import splu
from skfem import Basis, ElementTetP1, ElementVector, asm
from skfem.models.elasticity import lame_parameters, linear_elasticity
from kit import ROOT
from pickup_guide_geometry import ENTRY, EXIT
from stiffness import E_MPA, NU, mesh_body

OUT = ROOT / "generated/post-mount/positioning/station-guide"


def solve_yoke(size):
    mesh, volume = mesh_body("yoke", size, OUT / "yoke.step")
    xyz = mesh.p.T
    tris = mesh.facets[:, mesh.boundary_facets()].T
    vertices = xyz[tris]
    yz = vertices[:, :, 1:] - [0, 236]
    seat = tris[
        (np.abs(np.linalg.norm(yz, axis=2) - 9).max(axis=1) < 1e-6)
        & (vertices[:, :, 0].min(axis=1) >= ENTRY - 1e-6)
        & (vertices[:, :, 0].max(axis=1) <= EXIT + 1e-6)
    ]
    triangle = xyz[seat]
    area = (
        np.linalg.norm(
            np.cross(triangle[:, 1] - triangle[:, 0], triangle[:, 2] - triangle[:, 0]),
            axis=1,
        )
        / 2
    )
    assert 0.96 < area.sum() / (2 * np.pi * 9 * (EXIT - ENTRY)) < 1.001
    basis = Basis(mesh, ElementVector(ElementTetP1()))
    K = asm(linear_elasticity(*lame_parameters(E_MPA, NU)), basis).tocsc()
    fixed = np.isclose(xyz[:, 0], 0, atol=1e-7)
    dof = basis.nodal_dofs.T
    free = dof[~fixed].ravel()
    solver = splu(K[free][:, free].tocsc())
    poses = []
    for angle in range(0, 360, 45):
        direction = np.r_[0, np.cos(np.radians(angle)), np.sin(np.radians(angle))]
        normals = triangle.mean(axis=1)[:, 1:] - [0, 236]
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        weight = area * np.maximum(0, normals @ direction[1:])
        weight /= weight.sum()
        weights = np.bincount(
            seat.ravel(), weights=np.repeat(weight / 3, 3), minlength=len(xyz)
        )
        force = np.zeros(basis.N)
        force[dof] = weights[:, None] * 10 * direction
        u = np.zeros_like(force)
        u[free] = solver.solve(force[free])
        displacement = weights @ u[dof]
        reactions = (K @ u - force)[dof][fixed]
        np.testing.assert_allclose(reactions.sum(axis=0), -10 * direction, atol=1e-7)
        poses.append(
            dict(
                direction_deg=angle,
                seat_motion_mm=displacement.tolist(),
                along_mm=float(displacement @ direction),
            )
        )
    return dict(
        max_element_mm=size,
        elements=mesh.nelements,
        step_volume_mm3=volume,
        minimum_k_n_per_mm=10 / max(p["along_mm"] for p in poses),
        cases=poses,
    )


if __name__ == "__main__":
    results = [solve_yoke(h) for h in (3, 2, 1.4, 1.0, 0.85)]
    (OUT / "yoke-stiffness.json").write_text(
        json.dumps(
            dict(
                step_sha256=sha256((OUT / "yoke.step").read_bytes()).hexdigest(),
                meshes=results,
            ),
            indent=2,
        )
        + "\n"
    )
    for r in results:
        print(r["elements"], r["minimum_k_n_per_mm"])
