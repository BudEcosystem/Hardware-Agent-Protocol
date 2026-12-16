"""Stator carrier bending under two 10 N cable loads transmitted at the boot tips."""

import hashlib
import json

import numpy as np
from scipy.sparse.linalg import splu
from skfem import Basis, ElementTetP2, ElementVector, asm
from skfem.models.elasticity import lame_parameters, linear_elasticity

from stiffness import ROOT, E_MPA, NU, mesh_body

DEST = ROOT / "generated/motor-harness"


def solve(path, h):
    mesh, volume = mesh_body("stator-carrier", h, path)
    scalar = Basis(mesh, ElementTetP2())
    basis = Basis(mesh, ElementVector(ElementTetP2()), intorder=2)
    surface = mesh.boundary_facets()
    xyz = mesh.p.T[mesh.facets[:, surface].T]
    post = 68 / np.sqrt(2)
    fixed_faces = np.zeros(len(surface), bool)
    for x in (-post, post):
        radius = np.hypot(xyz[:, :, 0] - x, xyz[:, :, 1] - post)
        fixed_faces |= np.all(np.isclose(radius, 6, atol=1e-5), axis=1)
    fixed = basis.get_dofs(facets=surface[fixed_faces]).all()
    assert len(fixed) > 100
    free = np.setdiff1d(np.arange(basis.N), fixed)
    load = np.zeros((basis.N, 3))
    for x, radius in ((-20, 7.5), (20, 6.5)):
        rad = np.hypot(xyz[:, :, 0] - x, xyz[:, :, 2] - 48)
        mask = np.all(
            np.isclose(rad, radius, atol=1e-5)
            & (xyz[:, :, 1] >= 212 - 1e-7)
            & (xyz[:, :, 1] <= 224 + 1e-7),
            axis=1,
        )
        facets = surface[mask]
        assert len(facets) > 10
        tris = xyz[mask]
        area = (
            np.linalg.norm(
                np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1
            )
            / 2
        )
        weights = np.repeat(area / area.sum() / 3, 3)
        ids = scalar.edge_dofs[0, mesh.f2e[:, facets].T.ravel()]
        coords = scalar.doflocs[:, ids].T
        offset = coords - weights @ coords
        tensor = np.eye(3) * np.sum(weights * np.sum(offset**2, axis=1)) - offset.T @ (
            weights[:, None] * offset
        )
        for j, force in enumerate(10 * np.eye(3)):
            moment = np.cross([x, 344, 48] - weights @ coords, force)
            nodal = weights[:, None] * (
                force + np.cross(np.linalg.solve(tensor, moment), offset)
            )
            assert np.allclose(nodal.sum(axis=0), force) and np.allclose(
                np.cross(offset, nodal).sum(axis=0), moment
            )
            for dofs, f in zip(basis.split_indices(), nodal.T):
                np.add.at(load[:, j], dofs[ids], f)
    K = asm(linear_elasticity(*lame_parameters(E_MPA, NU)), basis).tocsc()
    displ = np.zeros_like(load)
    displ[free] = splu(K[free][:, free].tocsc()).solve(load[free])
    applied = np.array([load[idx].sum(axis=0) for idx in basis.split_indices()])
    reaction = K @ displ - load
    balanced = (
        np.array([reaction[idx].sum(axis=0) for idx in basis.split_indices()]) + applied
    )
    assert np.allclose(applied, 20 * np.eye(3)) and abs(balanced).max() < 1e-4
    motions = np.stack([displ[idx] for idx in basis.split_indices()], axis=1)
    return dict(
        max_mesh_size_mm=h,
        tetrahedra=int(mesh.nelements),
        volume_mm3=volume,
        peak_body_displacement_for_xyz_mm=np.linalg.norm(motions, axis=1)
        .max(axis=0)
        .tolist(),
        compliance_at_combined_load_mm_per_n=(load.T @ displ / 400).tolist(),
        reaction_error_n=float(abs(balanced).max()),
    )


if __name__ == "__main__":
    path = DEST / "stator-carrier.step"
    results = [solve(path, h) for h in (6.0, 4.0, 3.0)]
    report = dict(
        step_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        E_MPa=E_MPA,
        nu=NU,
        meshes=results,
    )
    (DEST / "carrier-stiffness.json").write_text(json.dumps(report, indent=2) + "\n")
    print(results[-1])
