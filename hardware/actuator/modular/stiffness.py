"""Reference-load static compliance of the STEP elbow and link and their arranged load paths."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import scipy
from scipy.sparse.linalg import splu

from kit import EXITS, ROOT, Layout

# Units throughout the solver are newtons and millimetres. Material is nominal 6061-T6.
E_MPA = 69600.0
NU = 0.331
# FHA-17C ratio 100, engineering guide tables 35.2 and 36.1.
GEAR_K1_NM_RAD = 13_000.0
GEAR_T1_NM = 7.0
TILT_NM_RAD = 64.0 / np.deg2rad(1 / 60)


def mesh_body(part, h, body_step=None):
    import gmsh
    from skfem import MeshTet

    step = body_step or ROOT / "generated" / f"{part}.step"
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(step))
        gmsh.model.occ.synchronize()
        solids = sorted(
            gmsh.model.getEntities(3), key=lambda e: gmsh.model.occ.getMass(*e)
        )
        if body_step is None:
            if len(solids) != 2 or not (120 < gmsh.model.occ.getMass(*solids[0]) < 135):
                raise ValueError("expected one machined body and one separate diamond pin")
            gmsh.model.occ.remove(solids[:1], recursive=True)
            gmsh.model.occ.synchronize()
        elif len(solids) != 1:
            raise ValueError("expected a single bare structural body")
        gmsh.option.setNumber("Mesh.MeshSizeMax", h)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(1.0, h))
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 18)
        gmsh.model.mesh.generate(3)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        order = np.argsort(tags)
        coord = coords.reshape(-1, 3)[order]
        cell_types, _, element_nodes = gmsh.model.mesh.getElements(3)
        if list(cell_types) != [4]:
            raise ValueError("expected first-order tetrahedra")
        tet = np.searchsorted(tags[order], element_nodes[0]).reshape(-1, 4)
        return MeshTet(coord.T.copy(), tet.T.copy()), gmsh.model.occ.getMass(*solids[-1])
    finally:
        gmsh.finalize()


def face(mesh, axis, location):
    exterior = mesh.facets[:, mesh.boundary_facets()]
    on_plane = np.all(
        np.isclose(mesh.p[axis, exterior], location, atol=1e-7, rtol=0), axis=0
    )
    tris = exterior[:, on_plane].T
    xyz = mesh.p.T[tris]
    areas = (
        np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
        / 2
    )
    area = areas.sum()
    if not 5150 < area < 5450:
        raise ValueError(f"unexpected interface land area {area}")
    # A P1 face under uniform traction gives one third of the triangle's load to each corner.
    weights = np.bincount(
        tris.ravel(), weights=np.repeat(areas / (3 * area), 3), minlength=mesh.nvertices
    )
    return weights, area


def solve(part, h, body_step=None, *, link_length_mm=None):
    if link_length_mm is not None and (
        part != "link" or not np.isfinite(link_length_mm) or link_length_mm <= 0
    ):
        raise ValueError("A custom face spacing requires a positive finite link length")
    mesh, cad_volume = mesh_body(part, h, body_step)
    output_axis = 2 if part == "link" else 0
    datum = EXITS[part][:3, 3].copy()
    if link_length_mm is not None:
        datum[2] = link_length_mm
    fixed, input_area = face(mesh, 2, 0)
    weights, output_area = face(mesh, output_axis, datum[output_axis])
    return solve_faces(mesh, cad_volume, h, datum, fixed, input_area, weights, output_area)


def solve_faces(mesh, cad_volume, h, datum, fixed, input_area, weights, output_area, *, young_mpa=E_MPA, poisson=NU):
    from skfem import Basis, ElementTetP1, ElementVector, asm
    from skfem.models.elasticity import lame_parameters, linear_elasticity

    xyz = mesh.p.T
    center = weights @ xyz
    r = xyz - center
    offset = datum - center
    inertia = np.eye(3) * (weights @ np.sum(r * r, axis=1)) - r.T @ (
        weights[:, None] * r
    )
    basis = Basis(mesh, ElementVector(ElementTetP1()))
    K = asm(linear_elasticity(*lame_parameters(young_mpa, poisson)), basis).tocsc()
    dofs = basis.nodal_dofs.T
    free = dofs[fixed == 0].ravel()
    solver = splu(K[free][:, free].tocsc())
    # Columns 0..2 apply Cartesian forces at the output datum. Columns 3..5 apply pure moments.
    test_loads = np.diag([100.0] * 3 + [1000.0] * 3)
    work_map = np.zeros((basis.N, 6))
    for j, (force, moment) in enumerate(zip(np.eye(6)[:, :3], np.eye(6)[:, 3:])):
        spin = np.linalg.solve(inertia, moment + np.cross(offset, force))
        work_map[dofs, j] = weights[:, None] * (force + np.cross(spin, r))
    loads = work_map @ test_loads
    u = np.zeros_like(loads)
    u[free] = solver.solve(loads[free])
    # Conjugate quantities are the area-weighted translation and best-fit small rotation at the datum.
    compliance = (work_map.T @ u) / test_loads.diagonal()
    residual = (K @ u - loads)[dofs]
    support = fixed > 0
    reaction = residual[support].sum(axis=0)
    moments = np.cross(xyz[support, None, :], residual[support].transpose(0, 2, 1)).sum(
        axis=0
    )
    applied_force = test_loads[:3].T
    applied_moment = test_loads[3:].T + np.cross(datum, applied_force)
    force_error = float(np.abs(reaction.T + applied_force).max())
    moment_error = float(np.abs(moments + applied_moment).max())
    assert force_error < 1e-6 and moment_error < 1e-4
    assert np.allclose(compliance, compliance.T, rtol=1e-6, atol=1e-14)
    assert np.linalg.eigvalsh(compliance).min() > 0
    volume = float(basis.dx.sum())
    assert abs(volume / cad_volume - 1) < 0.02
    return dict(
        mesh_size_mm=h,
        nodes=int(mesh.nvertices),
        tets=int(mesh.nelements),
        fixed_area_mm2=input_area,
        loaded_area_mm2=output_area,
        mesh_volume_mm3=volume,
        cad_volume_mm3=cad_volume,
        reaction_error_n=force_error,
        reaction_moment_error_nmm=moment_error,
        compliance=compliance.tolist(),
    )


def layout_baseline(path, parts, pose=None):
    layout = Layout.read(path)
    if pose is None:
        pose = [0.0] * layout.axes
    frames, tcp = layout.frames(pose)
    point = tcp[:3, 3] + tcp[:3, :3] @ layout.work_point_mm
    displacement = np.zeros((3, 3))
    gear = np.zeros((3, 3))
    bearing = np.zeros((3, 3))
    max_torque_nm = 0.0
    for (part, _), frame in zip(layout.modules, frames):
        rotation = frame[:3, :3]
        lever = point - (frame @ EXITS[part])[:3, 3]
        if part == "joint":
            for j, axis in enumerate(rotation.T):
                # d(TCP)/d(angle) and the equivalent moment arm share this Jacobian column.
                arm = np.cross(axis, lever)
                if j == 2:
                    max_torque_nm = max(
                        max_torque_nm, float(10 * np.linalg.norm(arm) / 1000)
                    )
                    gear += 10 * np.outer(arm, arm) / (1000 * GEAR_K1_NM_RAD)
                else:
                    bearing += 10 * np.outer(arm, arm) / (1000 * TILT_NM_RAD)
            continue
        C = np.array(parts[part][-1]["compliance"])
        for i, force in enumerate(np.eye(3) * 10.0):
            wrench = np.r_[rotation.T @ force, rotation.T @ np.cross(lever, force)]
            motion = C @ wrench
            displacement[:, i] += rotation @ motion[:3] + np.cross(
                rotation @ motion[3:], lever
            )
    assert np.allclose(displacement, displacement.T, rtol=1e-8, atol=1e-12)
    values, directions = np.linalg.eigh(displacement)
    combined, combined_dirs = np.linalg.eigh(displacement + gear + bearing)
    direction = combined_dirs[:, -1]
    return dict(
        layout_identity=layout.identity,
        joint_angles_deg=pose,
        load_point_mm=point.tolist(),
        delta_xyz_mm_for_10n_world_xyz=displacement.tolist(),
        max_deflection_mm_per_10n=float(values[-1]),
        corresponding_unit_load_xyz=directions[:, -1].tolist()
        if values[-1] > 0
        else None,
        joint_model=dict(
            axial_torsion_mm_per_10n=gear.tolist(),
            bearing_tilt_mm_per_10n=bearing.tolist(),
            max_axial_torque_under_10n_nm=max_torque_nm,
            zero_preload_within_k1_range=max_torque_nm <= GEAR_T1_NM,
            combined_peak_direction_xyz=direction.tolist(),
            combined_peak_mm_per_10n=float(combined[-1]),
            contribution_along_peak_mm={
                k: float(direction @ v @ direction)
                for k, v in (
                    ("passives", displacement),
                    ("gear", gear),
                    ("bearing", bearing),
                )
            },
        ),
    )


def main(out, sizes):
    parts = {p: [] for p in ("link", "elbow")}
    for part, rows in parts.items():
        for h in sizes:
            row = solve(part, h)
            rows.append(row)
            print(
                part, h, row["nodes"], np.diag(row["compliance"])[:3] * 100, flush=True
            )
    out.write_text(json.dumps(report(parts), indent=2) + "\n")


def report(parts):
    import gmsh
    import skfem

    changes = {}
    for p, rows in parts.items():
        prev, final = [np.diag(r["compliance"]) for r in rows[-2:]]
        changes[p] = (100 * np.abs(prev - final) / final).tolist()
    # Euler-Bernoulli bending of the uniform tube only, with rigid flange offsets and a tip force.
    I = np.pi * (22**4 - 16**4) / 4
    beam = 100 * (120**3 - 10**3) / (3 * E_MPA * I)
    return dict(
        material=dict(young_mpa=E_MPA, poisson=NU),
        method="linear isoparametric P1 tetrahedra",
        catalog_joint_springs=dict(
            axial_k1_nm_rad=GEAR_K1_NM_RAD,
            first_breakpoint_nm=GEAR_T1_NM,
            bearing_tilt_nm_rad=TILT_NM_RAD,
            reference_load_n=10.0,
            preload_nm=0.0,
            rotation_datum="nominal output mating plane",
        ),
        versions=dict(
            gmsh=gmsh.__version__, scipy=scipy.__version__, skfem=skfem.__version__
        ),
        step_sha256={
            p: hashlib.sha256(
                (ROOT / "generated" / f"{p}.step").read_bytes()
            ).hexdigest()
            for p in parts
        },
        parts=parts,
        relative_last_mesh_change_diagonal_pct=changes,
        link_beam_bending_mm_per_100n=beam,
        layouts={
            p.stem: layout_baseline(p, parts)
            for p in sorted((ROOT / "layouts").glob("*.json"))
        },
        six_axis_round_trip_poses=[
            layout_baseline(ROOT / "layouts/six-axis.json", parts, row["angles_deg"])
            for row in json.loads((ROOT / "generated/workspace.json").read_text())[
                "round_trips"
            ]
        ],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--sizes", type=float, nargs="+", default=[6.0, 4.0, 3.0, 2.4])
    a = p.parse_args()
    if len(a.sizes) < 2 or not all(0 < b < c for c, b in zip(a.sizes, a.sizes[1:])):
        p.error("give two or more decreasing positive mesh sizes in mm")
    main(a.out, a.sizes)
