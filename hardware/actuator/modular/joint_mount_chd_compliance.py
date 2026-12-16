"""Elastic rotations of the two machined adaptations with their seats clamped."""

from hashlib import sha256
import json
import sys
from pathlib import Path
import numpy as np
from stiffness import mesh_body, solve_faces

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"


def land(mesh, z, rmax):
    faces = mesh.facets[:, mesh.boundary_facets()].T
    points = mesh.p.T[faces]
    pick = np.all(np.isclose(points[:, :, 2], z, rtol=0, atol=1e-6), axis=1)
    # Ignore unloaded outer material at the stator mounting face.
    pick &= np.linalg.norm(points[:, :, :2].mean(axis=1), axis=1) <= rmax
    tri = faces[pick]
    v = points[pick]
    a = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
    weights = np.bincount(
        tri.ravel(), weights=np.repeat(a / 3 / a.sum(), 3), minlength=mesh.nvertices
    )
    return weights, float(a.sum())


def run(name):
    carrier = name == "stator-carrier"
    path = OUT / (name + ".step")
    rows = []
    for h in (5, 3.5, 2.5, 1.8):
        mesh, volume = mesh_body(name, h, path)
        fixed, area = land(mesh, 107 if carrier else 136.5, 77 if carrier else 18.04)
        z = 132 if carrier else 160
        w, out_area = land(mesh, z, 36.5 if carrier else 48)
        assert (
            (650 < area < 850 and 1450 < out_area < 1800)
            if carrier
            else (450 < area < 850 and 4950 < out_area < 5650)
        )
        row = solve_faces(
            mesh, volume, h, np.array([0, 0, z]), fixed, area, w, out_area
        )
        C = np.array(row["compliance"])
        row["axial_torsional_stiffness_nm_rad"] = float(0.001 / C[5, 5])
        row["minimum_transverse_tilt_stiffness_nm_rad"] = float(
            0.001 / np.linalg.eigvalsh(C[3:5, 3:5]).max()
        )
        rows.append(row)
        print(
            name,
            h,
            area,
            out_area,
            row["minimum_transverse_tilt_stiffness_nm_rad"],
            flush=True,
        )
    (OUT / (name + "-fea.json")).write_text(
        json.dumps(
            dict(step_sha256=sha256(path.read_bytes()).hexdigest(), results=rows),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run(sys.argv[1])
