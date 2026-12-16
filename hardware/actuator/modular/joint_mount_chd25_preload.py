"""Estimate clamp loads for transmitting shaft torque across the two clamp faces."""

import csv
import json
import numpy as np

from joint_mount_chd25_layout import OUT
from stiffness import mesh_body


def contact(part, z, outer, inner):
    mesh, _ = mesh_body(part, 2.5, OUT / (part + ".step"))
    faces = mesh.p.T[mesh.facets[:, mesh.boundary_facets()].T]
    mid = faces.mean(axis=1)
    keep = np.all(np.isclose(faces[:, :, 2], z, atol=1e-6, rtol=0), axis=1)
    radii = np.linalg.norm(mid[:, :2], axis=1)
    keep &= (radii < outer) & (radii > inner - 0.2)
    tri = faces[keep]
    areas = 0.5 * np.linalg.norm(
        np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1
    )
    r = radii[keep]
    return dict(
        area_mm2=float(areas.sum()),
        uniform_pressure_radius_mm=float(np.average(r, weights=areas)),
        uniform_wear_radius_mm=float(areas.sum() / sum(areas / r)),
        inner_radius_mm=inner,
    )


def run():
    lands = {
        k: contact(k, *dims)
        for k, dims in (
            ("stator-carrier", (132, 45, 34.2)),
            ("rotor-adapter", (137, 23, 9)),
        )
    }
    demand = json.loads((OUT / "loads.json").read_bytes())["achieved_on_sample"]
    cases = {
        "upright_holding": demand["upright_static"]["nm"],
        "any_holding": demand["any_static"]["nm"],
        "rated_shaft": 126.0,
        "fast_stop_witness": demand["any_powered_stop"]["trace_max_nm"],
        "catalog_peak": 184.0,
    }
    with (OUT / "preload.csv").open("w", newline="") as file:
        w = csv.writer(file)
        w.writerow(
            [
                "interface",
                "assumed friction",
                "load case",
                "shaft Nm",
                "pressure model",
                "effective radius mm",
                "required retained N per screw",
            ]
        )
        for k, land in lands.items():
            for key in (
                "uniform_pressure_radius_mm",
                "uniform_wear_radius_mm",
                "inner_radius_mm",
            ):
                r = land[key]
                for mu in (0.1, 0.15, 0.2):
                    for case, tau in cases.items():
                        load = tau * 1000 / (8 * mu * r)
                        assert abs(8 * mu * r * 0.001 * load - tau) < 1e-9
                        w.writerow([k, mu, case, tau, key, r, load])
    (OUT / "clamp-faces.json").write_text(json.dumps(lands, indent=2) + "\n")


if __name__ == "__main__":
    run()
