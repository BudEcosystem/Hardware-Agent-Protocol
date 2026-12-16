"""Project the fixture's six-load solid elasticity result to the microscope socket."""

from hashlib import sha256
import json

import numpy as np
from joint_mount_chd_precision import OUT, BASE, project
from kit import Layout, transform
from stiffness import mesh_body, solve_faces


def patch(mesh, z, pick):
    faces = mesh.facets[:, mesh.boundary_facets()].T
    xyz = mesh.p.T[faces]
    on_plane = np.all(np.isclose(xyz[:, :, 2], z, rtol=0, atol=1e-7), axis=1)
    selected = on_plane & pick(xyz[:, :, :2].mean(axis=1))
    tri = faces[selected]
    v = xyz[selected]
    areas = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
    weights = np.bincount(
        tri.ravel(),
        weights=np.repeat(areas / areas.sum() / 3, 3),
        minlength=mesh.nvertices,
    )
    return weights, float(areas.sum())


def main():
    dest = OUT / "foundation"
    dims = json.loads((dest / "fit.json").read_bytes())["dimensions"]
    layout = Layout.read(BASE / "layout.json")
    targets = json.loads((OUT / "static-loads.json").read_bytes())["cases"]
    schedule = [
        ("scalloped-foot", -10, 0, 69600.0, 0.331),
        ("support-plate", dims["frame_contact_z_mm"], -10, 200000.0, 0.30),
    ]
    results = {}
    for name, zin, zout, young, nu in schedule:
        path = dest / (name + ".step")
        rows = []
        for size in (6, 4, 3):
            mesh, volume = mesh_body(name, size, path)
            # Full, sticking local lands represent preloaded interfaces.
            # Corner supports model four 30 x 30 mm flat frame bosses.
            if name == "support-plate":
                fixed, ai = patch(mesh, zin, lambda xy: np.min(abs(xy), axis=1) >= 60)
                loaded, ao = patch(
                    mesh,
                    zout,
                    lambda xy: (np.linalg.norm(xy, axis=1) >= 48)
                    & (np.linalg.norm(xy, axis=1) <= 68),
                )
            else:
                fixed, ai = patch(
                    mesh, zin, lambda xy: np.linalg.norm(xy, axis=1) >= 48
                )
                loaded, ao = patch(
                    mesh, zout, lambda xy: np.linalg.norm(xy, axis=1) <= 48
                )
            assert ai > 2700 and ao > 4000
            row = solve_faces(
                mesh,
                volume,
                size,
                np.array([0, 0, zout]),
                fixed,
                ai,
                loaded,
                ao,
                young_mpa=young,
                poisson=nu,
            )
            rows.append(row)
            print(name, size, row["nodes"], flush=True)
        results[name] = dict(
            sha256=sha256(path.read_bytes()).hexdigest(),
            young_mpa=young,
            poisson=nu,
            meshes=rows,
        )
    refinements = []
    for i in range(3):
        cases = []
        for index, case in enumerate(targets):
            _, tcp = layout.frames(case["target_deg"])
            for offset in (25, 50):
                tip = tcp[:3, 3] + offset * tcp[:3, 2]
                delta = np.zeros((3, 3))
                for name, _, z, _, _ in schedule:
                    C = np.array(results[name]["meshes"][i]["compliance"])
                    delta += project(transform(z=z), tip, C)
                lateral = 10 * np.linalg.svd(tcp[:3, :2].T @ delta, compute_uv=False)[0]
                cases.append(
                    dict(
                        pose=index,
                        offset_mm=offset,
                        lateral_mm=lateral,
                        total_mm=10 * np.linalg.eigvalsh(delta).max(),
                    )
                )
        refinements.append(
            dict(
                mesh_size_mm=results["support-plate"]["meshes"][i]["mesh_size_mm"],
                maximum_total=max(cases, key=lambda r: r["total_mm"]),
                maximum_lateral=max(cases, key=lambda r: r["lateral_mm"]),
            )
        )
    report = dict(parts=results, refinements=refinements, load_n=10)
    (dest / "elasticity.json").write_text(json.dumps(report, indent=2) + "\n")
    print(refinements, flush=True)


if __name__ == "__main__":
    main()
