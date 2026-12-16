"""Recover the rigid pickup properties in the flange frame from the installed STEP."""

from hashlib import sha256
import json

import cadquery as cq
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from cad import location
from joint_mount_chd_installed_fasteners import OUT, parts


def tensor(s):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(s.wrapped, props)
    m = props.MatrixOfInertia()
    return np.array([[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])


def run():
    path = OUT / "installed-arm.step"
    body = parts(path)
    audit = json.loads((OUT / "assembly-audit.json").read_bytes())
    inv = location(np.array(audit["tcp"])).inverse
    solids = [
        body[name][0].moved(inv)
        for name in ["Terminal socket", *(f"Pickup M6x12 {i}" for i in range(1, 5))]
    ]
    dens = np.array([2.81e-6] + [7.85e-6] * 4)
    mass = np.array([s.Volume() for s in solids]) * dens
    positions = np.array([s.Center().toTuple() for s in solids])
    center = np.average(positions, axis=0, weights=mass)
    I = np.zeros((3, 3))
    for s, rho, m, d in zip(solids, dens, mass, positions - center, strict=True):
        I += (rho * tensor(s) + m * (d @ d * np.eye(3) - np.outer(d, d))) * 1e-6
    # Independent two-material aggregation from the volumes of a compound and its tool.
    compound = cq.Compound.makeCompound(solids)
    combined_center = np.array(compound.Center().toTuple())

    def at_origin(s, c):
        return tensor(s) + s.Volume() * (c @ c * np.eye(3) - np.outer(c, c))

    second = (
        dens[1] * at_origin(compound, combined_center)
        + (dens[0] - dens[1]) * at_origin(solids[0], positions[0])
        - mass.sum() * (center @ center * np.eye(3) - np.outer(center, center))
    ) * 1e-6
    np.testing.assert_allclose(I, second, rtol=1e-8, atol=1e-12)
    assert np.linalg.eigvalsh(I).min() > 0
    result = dict(
        installed_step_sha256=sha256(path.read_bytes()).hexdigest(),
        density_kg_m3=(dens * 1e9).tolist(),
        mass_kg=float(mass.sum()),
        center_mm=center.tolist(),
        inertia_kgm2=I.tolist(),
        component_mass_kg=mass.tolist(),
        solid_screw_envelope_total_mass_kg=float(
            mass[0] + 4 * np.pi * (5**2 * 6 + 3**2 * 12) * dens[1]
        ),
    )
    assert np.isclose(result["mass_kg"], audit["combined_tool_mass_kg"])
    (OUT / "pickup-properties.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
