"""Re-size only the split inserts and bend-support grooves for the HELU 25469 jacket."""

import json
import cadquery as cq
import numpy as np
import trimesh
from cad import disc
from joint_mount_chd_roboflex import OD, DEST
from joint_mount_chd_power_clamp import CHANNELS, SPLIT, Z0, Z1, RUBBER, build, liner
from joint_mount_chd_cabinet_guide_cad import split_guide
from joint_mount_chd_cable_spans import CLAMP


def fit_part(name, shape, turn):
    cq.exporters.export(shape, str(DEST / (name + ".step")))
    plain = cq.importers.importStep(str(DEST / (name + ".step"))).val()
    oriented = plain.rotate((0, 0, 0), (1, 0, 0), turn) if turn else plain
    b = oriented.BoundingBox()
    stl = DEST / (name + "-fit.stl")
    oriented.translate(
        (-(b.xmax + b.xmin) / 2, -(b.ymax + b.ymin) / 2, -b.zmin)
    ).exportStl(str(stl), tolerance=0.03, angularTolerance=0.08)
    mesh = trimesh.load_mesh(stl)
    assert (
        mesh.is_watertight
        and mesh.body_count == 1
        and mesh.is_winding_consistent
        and abs(mesh.bounds[0, 2]) < 1e-5
    )
    assert abs(mesh.volume / plain.Volume() - 1) < 0.002


def liners(radius):
    half = liner(radius)
    return {
        "inner-liner": half,
        "outer-liner": half.rotate((0, SPLIT, 0), (0, SPLIT, 1), 180),
    }


def run():
    DEST.mkdir(exist_ok=True, parents=True)
    parts = {n: s for n, (s, rho) in build().items()}
    fitted = liners(OD / 2)
    parts.update(fitted)
    free = liner(OD / 2 - 0.15)
    fit_part("liner", free, 0)
    cable = [disc(OD / 2, Z0 - 2, Z1 - Z0 + 4, (x, SPLIT)) for x in CHANNELS]
    grip = cq.Compound.makeCompound(list(fitted.values()))
    old = cq.Compound.makeCompound(list(liners(3.0).values()))
    assert all(
        abs(old.distance(w) - 0.25) < 1e-6 and grip.intersect(w).Volume() < 1e-6
        for w in cable
    )
    overlap = [free.intersect(w).Volume() for w in cable]
    assert min(overlap) > 0
    assembly = cq.Assembly(name="roboflex-clamp")
    for n, s in parts.items():
        assembly.add(s, name=n)
    for i, s in enumerate(cable):
        assembly.add(s, name=f"jacket-{i + 1}")
    assembly.export(str(DEST / "installed-clamp.step"))
    props = json.loads((CLAMP / "geometry.json").read_bytes())["parts"]
    for name, s in fitted.items():
        mass = free.Volume() * RUBBER * 1e-9
        props[name] = dict(
            mass_kg=mass,
            center_m=(np.array(s.Center().toTuple()) / 1000).tolist(),
            inertia_kgm2=(
                np.asarray(cq.Shape.matrixOfInertia(s)) * mass / s.Volume() * 1e-6
            ).tolist(),
        )
    guide = split_guide(OD / 2 + 0.25)
    for name, key in [
        ("end-cheek", "slice-0"),
        ("spacer", "slice-1"),
        ("opposite-cheek", "slice-4"),
    ]:
        fit_part(name, guide[key], 90)
    data = dict(
        parts=props,
        mass_kg=sum(p["mass_kg"] for p in props.values()),
        old_liner_radial_play_mm=old.distance(cable[0]),
        new_liner_free_groove_mm=OD - 0.3,
        free_liner_interference_per_channel_mm3=overlap,
        installed_guide_radial_gap_mm=0.25,
    )
    (DEST / "clamp-properties.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    run()
