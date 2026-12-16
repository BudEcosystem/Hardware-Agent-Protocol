"""Compare three camera brackets using quadratic tetrahedra, N and mm."""

import json

import numpy as np
from scipy.sparse.linalg import splu
from skfem import Basis, ElementTetP2, ElementVector, LinearForm, asm
from skfem.models.elasticity import lame_parameters, linear_elasticity

from stiffness import E_MPA, NU, ROOT, mesh_body, layout_baseline
from kit import Layout

DEST = ROOT / "generated/camera-head"


def land_samples(mesh, scalar):
    """Cubic-exact surface quadrature on the part of each triangle covered by the camera."""
    facets = mesh.boundary_facets()
    xyz = mesh.p.T[mesh.facets[:, facets].T]
    land = facets[np.all(abs(xyz[:, :, 1] + 14.5) < 1e-7, axis=1)]
    points, weights, shapes, indices = [], [], [], []
    for f in land:
        tri = mesh.facets[:, f]
        poly = list(zip(mesh.p.T[tri], np.eye(3)))
        for axis, edge, sign in ((2, 128, 1), (0, -14.5, 1), (0, 14.5, -1)):
            clipped = []
            for (a, wa), (b, wb) in zip(poly, poly[1:] + poly[:1]):
                da, db = sign * (a[axis] - edge), sign * (b[axis] - edge)
                if da >= 0:
                    clipped.append((a, wa))
                if da * db < 0:
                    t = da / (da - db)
                    clipped.append((a + t * (b - a), wa + t * (wb - wa)))
            poly = clipped
        edges = mesh.f2e[:, f]
        order = {node: i for i, node in enumerate(tri)}
        local_edges = [(order[a], order[b]) for a, b in mesh.edges[:, edges].T]
        dofs = np.r_[scalar.nodal_dofs[0, tri], scalar.edge_dofs[0, edges]]
        for j in range(1, len(poly) - 1):
            verts, coords = map(np.array, zip(poly[0], poly[j], poly[j + 1]))
            area = (
                np.linalg.norm(np.cross(verts[1] - verts[0], verts[2] - verts[0])) / 2
            )
            for bary, w in (
                ([1 / 3] * 3, -27 / 48),
                ([0.6, 0.2, 0.2], 25 / 48),
                ([0.2, 0.6, 0.2], 25 / 48),
                ([0.2, 0.2, 0.6], 25 / 48),
            ):
                l = bary @ coords
                points.append(bary @ verts)
                weights.append(w * area)
                shapes.append(
                    [*(l * (2 * l - 1)), *[4 * l[a] * l[b] for a, b in local_edges]]
                )
                indices.append(dofs)
    return map(np.array, (points, weights, shapes, indices))


def solve(path, h, gravity=False):
    mesh, volume = mesh_body("bracket", h, path)
    scalar = Basis(mesh, ElementTetP2())
    basis = Basis(mesh, ElementVector(ElementTetP2()), intorder=2)
    pts, weights, N, indices = land_samples(mesh, scalar)
    contact = float(weights.sum())
    assert 1180 < contact < 1205 and np.allclose(N.sum(axis=1), 1)
    weights /= contact
    center = weights @ pts
    r = pts - center
    I = np.eye(3) * (weights @ np.sum(r * r, axis=1)) - r.T @ (weights[:, None] * r)
    tip = np.array([0.0, 0.0, 182.0])

    def surface(force, moment):
        spin = np.linalg.solve(I, moment)
        traction = force + np.cross(spin, r)
        assert np.allclose(weights @ traction, force, atol=1e-9)
        assert np.allclose(weights @ np.cross(r, traction), moment, atol=1e-9)
        load = np.zeros(basis.N)
        for d, vector_ids in enumerate(basis.split_indices()):
            np.add.at(
                load, vector_ids[indices], (weights * traction[:, d])[:, None] * N
            )
        return load

    wrench = np.column_stack([surface(f, np.cross(tip - center, f)) for f in np.eye(3)])
    if gravity:
        # Camera load enters through the mount. The mated plug transmits its weight here.
        # Allocate the entire exposed tail here as a conservative camera-side load case.
        head = json.loads((DEST / "head.json").read_text())
        attached = json.loads((DEST / "access-and-tolerance.json").read_text())[
            "attached_centers_mm"
        ]
        mass = sum(head["part_mass_kg"][k] for k in attached)
        cg = (
            sum(head["part_mass_kg"][k] * np.array(c) for k, c in attached.items())
            / mass
        )
        sensor = [0.0, 0.0, head["sensor_z_mm"]]
        probe = np.column_stack(
            [surface(f, np.cross(sensor - center, f)) for f in np.eye(3)]
            + [surface(np.zeros(3), m) for m in np.eye(3)]
        )
        gravity_load = np.column_stack(
            [
                mass * surface(f, np.cross(cg - center, f))
                + 2.7e-6 * asm(LinearForm(lambda v, w: v[j]), basis)
                for j, f in enumerate(np.eye(3))
            ]
        )
        wrench = np.column_stack((wrench, gravity_load))
    fixed = basis.get_dofs(
        facets=mesh.facets_satisfying(
            lambda x: np.isclose(x[2], 10), boundaries_only=True
        )
    ).all()
    assert np.allclose(basis.doflocs[2, fixed], 10)
    free = np.setdiff1d(np.arange(basis.N), fixed)
    K = asm(linear_elasticity(*lame_parameters(E_MPA, NU)), basis).tocsc()
    u = np.zeros_like(wrench)
    u[free] = splu(K[free][:, free].tocsc()).solve(wrench[free])
    compliance = wrench[:, :3].T @ u[:, :3]
    reactions = K @ u - wrench
    reaction = np.array([reactions[v].sum(axis=0) for v in basis.split_indices()])
    applied = np.array([wrench[v].sum(axis=0) for v in basis.split_indices()])
    err = float(abs(reaction + applied).max())
    assert err < 1e-5 and np.min(np.linalg.eigvalsh(compliance)) > 0
    if gravity:
        response = probe.T @ u[:, 3:]
        out = dict(
            translation_mm_per_mps2=response[:3].tolist(),
            rotation_rad_per_mps2=response[3:].tolist(),
            body_loads_kg=applied[:, 3:].diagonal().tolist(),
            camera_side_mass_kg=mass,
            camera_side_cg_mm=cg.tolist(),
            sensor_mm=sensor,
            mesh_size_mm=h,
        )
        (DEST / "gravity.json").write_text(json.dumps(out, indent=2) + "\n")
    return dict(
        mesh_mm=h,
        tets=int(mesh.nelements),
        dofs=int(basis.N),
        mass_kg=volume * 2.7e-6,
        contact_area_mm2=contact,
        max_reaction_error_n=err,
        compliance_mm_per_n=compliance.tolist(),
        peak_displacement_mm_per_10n=float(np.linalg.eigvalsh(compliance)[-1] * 10),
    )


def assembly_result(result):
    gates = json.loads((ROOT / "generated/stiffness.json").read_text())["parts"]
    gates["elbow"] = json.loads(
        (ROOT / "generated/guided-elbow/stiffness.json").read_text()
    )
    motion = json.loads((DEST / "compact-motion.json").read_text())["hms"]
    path = ROOT / "layouts/guided-camera/six-axis-360-ace.json"
    arm = layout_baseline(path, gates, motion["observed_deg"])
    assert np.allclose(
        arm["load_point_mm"], motion["measured_rigid_load_point_mm"], atol=1e-6
    )
    _, tip = Layout.read(path).frames(motion["observed_deg"])
    R = tip[:3, :3]
    bracket = 10 * R @ np.array(result["bracket"][-1]["compliance_mm_per_n"]) @ R.T
    joint = arm["joint_model"]
    total = (
        bracket
        + np.array(arm["delta_xyz_mm_for_10n_world_xyz"])
        + np.array(joint["axial_torsion_mm_per_10n"])
        + np.array(joint["bearing_tilt_mm_per_10n"])
    )
    displacement = total @ motion["force_n"] / 10
    return dict(
        zero_preload_linear_arm=arm,
        bracket_delta_xyz_mm_for_10n_world_xyz=bracket.tolist(),
        max_combined_mm_per_10n=float(np.linalg.eigvalsh(total)[-1]),
        reference_force_n=motion["force_n"],
        combined_delta_mm=displacement.tolist(),
        combined_magnitude_mm=float(np.linalg.norm(displacement)),
    )


if __name__ == "__main__":
    import sys

    if "--combine" in sys.argv:
        result = json.loads((DEST / "stiffness.json").read_text())
        (DEST / "assembly-stiffness.json").write_text(
            json.dumps(assembly_result(result), indent=2) + "\n"
        )
        sys.exit(0)
    if "--gravity" in sys.argv:
        solve(DEST / "bracket.step", 3.0, gravity=True)
        sys.exit(0)
    result = {}
    for name in ("unribbed-comparison", "solid-rib-comparison", "bracket"):
        result[name] = []
        for h in (5.0, 4.0, 3.0):
            row = solve(
                DEST / (name + ".step"), h, gravity=(name == "bracket" and h == 3.0)
            )
            result[name].append(row)
            print(name, h, row["peak_displacement_mm_per_10n"], flush=True)
    (DEST / "stiffness.json").write_text(json.dumps(result, indent=2) + "\n")
    (DEST / "assembly-stiffness.json").write_text(
        json.dumps(assembly_result(result), indent=2) + "\n"
    )
