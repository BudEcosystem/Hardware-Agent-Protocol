"""Measure differential-target compliance of the native machined cross plate."""

import json
from pathlib import Path

import numpy as np
from scipy.sparse.linalg import splu
from skfem import Basis, ElementTetP1, ElementVector, asm
from skfem.models.elasticity import lame_parameters, linear_elasticity

from stiffness import mesh_body, E_MPA, NU

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20/metrology"
ARCMIN = 10800 / np.pi


def solve(size):
    mesh, volume = mesh_body("cross-plate", size, OUT / "cross-plate.step")
    xyz = mesh.p.T
    basis = Basis(mesh, ElementVector(ElementTetP1()))
    dofs = basis.nodal_dofs.T
    k = asm(linear_elasticity(*lame_parameters(E_MPA, NU)), basis).tocsc()
    triangles = mesh.facets[:, mesh.boundary_facets()].T
    points = xyz[triangles]
    areas = (
        np.linalg.norm(
            np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1
        )
        / 2
    )
    probes = Basis(mesh, ElementTetP1()).probes(
        np.array([[7.999, 80, 5], [7.999, -80, 5]]).T
    )
    bottom = np.isclose(xyz[:, 2], 0, atol=1e-7)
    foot = np.zeros(len(xyz), bool)
    for x in [-np.sqrt(800), np.sqrt(800)]:
        for y in [-np.sqrt(800), np.sqrt(800)]:
            foot |= np.hypot(xyz[:, 0] - x, xyz[:, 1] - y) <= 6
    r = np.linalg.norm(xyz[:, :2], axis=1)
    result = {}
    for label, region in [
        ("clamped_face", (r >= 24.04) & (r <= 48)),
        ("four_bolt_footprints", foot),
    ]:
        fixed = dofs[region & bottom].ravel()
        assert len(fixed) >= 24
        free = np.setdiff1d(np.arange(basis.N), fixed)
        lu = splu(k[free][:, free].tocsc())
        trials = []
        for sign in [-1, 0, 1]:
            f = np.zeros(basis.N)
            # Both indicator tips press on the +X face, with 0.2 N mismatch.
            f[dofs[:, 0]] = probes.T @ np.array([-0.6, -0.4])
            bore_weights = []
            for side in [-1, 1]:
                d = np.hypot(points[:, :, 0] - side * 100, points[:, :, 1])
                idx = np.all(np.isclose(d, 3.1, atol=1e-6), axis=1) & (
                    np.ptp(points[:, :, 2], axis=1) > 1e-6
                )
                w = areas[idx] * np.maximum(
                    0, (sign or 1) * side * points[idx, :, 1].mean(axis=1) / 3.1
                )
                assert w.sum() > 0
                nodal = np.bincount(
                    triangles[idx].ravel(),
                    np.repeat(w / (3 * w.sum()), 3),
                    minlength=len(xyz),
                )
                f[dofs[:, 1]] += side * sign * 40 * nodal
                bore_weights.append(nodal)
            u = np.zeros(basis.N)
            u[free] = lu.solve(f[free])
            reactions = np.zeros_like(f)
            reactions[fixed] = (k @ u - f)[fixed]
            net = (reactions + f)[dofs]
            force_res = np.linalg.norm(net.sum(axis=0))
            moment_res = np.linalg.norm(np.cross(xyz, net).sum(axis=0))
            assert force_res < 1e-6 and moment_res < 1e-3 and f @ u > 0
            ux = probes @ u[dofs[:, 0]]
            uy = [w @ u[dofs[:, 1]] for w in bore_weights]
            trials.append(
                dict(
                    sign=sign,
                    applied_z_nm=float(np.cross(xyz, f[dofs]).sum(axis=0)[2] / 1000),
                    probe_arcmin=float((ux[1] - ux[0]) / 160 * ARCMIN),
                    load_wing_arcmin=float((uy[1] - uy[0]) / 200 * ARCMIN),
                    force_residual_n=float(force_res),
                    moment_residual_nmm=float(moment_res),
                )
            )
        result[label] = dict(fixed_nodes=len(fixed) // 3, trials=trials)
    return dict(
        mesh_size_mm=size,
        nodes=len(xyz),
        tetrahedra=mesh.nelements,
        volume_step_mm3=volume,
        models=result,
    )


if __name__ == "__main__":
    runs = [solve(h) for h in (4.5, 3, 2)]
    print(json.dumps(runs, indent=2), file=(OUT / "elasticity.json").open("w"))
