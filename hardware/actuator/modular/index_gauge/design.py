"""Export an eccentric through-beam indexing flag, using the stock TA90-A input face."""

from dataclasses import asdict
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import AL, STEEL, disc, input_face, location, clock_pin, output_face
from kit import Layout, ROOT, transform
from rigid_tool import RigidTool

HERE = Path(__file__).resolve().parent
CAD = HERE / "cad"
PILOT = (150.0, 0.0, 14.0)


def bounds(shape):
    b = shape.BoundingBox()
    return [round(v, 6) for v in (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)]


def build(meshes):
    CAD.mkdir(exist_ok=True)
    meshes.mkdir(parents=True, exist_ok=True)
    pad = input_face()
    flag = cq.Solid.makeBox(140, 24, 8, cq.Vector(20, -12, 10)).cut(
        disc(2.5, 9, 10, (150, 0))
    )
    nose = cq.Solid.makeBox(10, 6, 8, cq.Vector(159, -3, 10))
    flag = flag.fuse(nose).clean()
    solid = pad.fuse(flag).clean()
    assert len(solid.Solids()) == 1 and solid.isValid()
    cq.exporters.export(solid, str(CAD / "flag.step"))
    flag_shape = cq.importers.importStep(str(CAD / "flag.step")).val()
    assert abs(flag_shape.Volume() - solid.Volume()) < 1e-4
    parts = [("Flag", flag_shape, AL)]
    boxes = [[20, -12, 10, 160, 12, 18], bounds(nose)]
    # M6 x 20 shoulder-free screw envelope, washer 1.6 thick, nominal socket recess.
    for j in range(4):
        a = math.radians(45 + j * 90)
        x, y = 40 * math.cos(a), 40 * math.sin(a)
        washer = disc(6, 10, 1.6, (x, y)).cut(disc(3.2, 9, 4, (x, y)))
        head = disc(5, 11.6, 6, (x, y))
        socket = (
            cq.Workplane("XY")
            .workplane(offset=14.6)
            .center(x, y)
            .polygon(6, 5 / math.cos(math.pi / 6))
            .extrude(5)
            .val()
        )
        screw = disc(3, -8.4, 20, (x, y)).fuse(head.cut(socket)).clean()
        assert (
            flag_shape.intersect(screw).Volume() < 1e-5
            and flag_shape.intersect(washer).Volume() < 1e-5
        )
        # Keep the 12 mm driver-access cylinder clear above each head.
        assert flag_shape.intersect(disc(6, 10.001, 35, (x, y))).Volume() < 1e-5
        parts.extend([(f"Washer{j+1}", washer, STEEL), (f"Screw{j+1}", screw, STEEL)])
        boxes.append([x - 6, y - 6, 10, x + 6, y + 6, 17.6])
    mass = np.array([s.Volume() * rho * 1e-9 for _, s, rho in parts])
    centers = np.array([s.Center().toTuple() for _, s, _ in parts])
    com = np.average(centers, axis=0, weights=mass)
    tensor = np.zeros((3, 3))
    assembly = cq.Assembly(name="Installed-index-flag")
    for (name, shape, rho), kg, r in zip(parts, mass, (centers - com) * 0.001):
        tensor += np.array(cq.Shape.matrixOfInertia(shape)) * rho * 1e-15 + kg * (
            np.dot(r, r) * np.eye(3) - np.outer(r, r)
        )
        assembly.add(
            shape,
            name=name,
            color=(
                cq.Color(0.48, 0.62, 0.69)
                if name == "Flag"
                else cq.Color(0.32, 0.33, 0.34)
            ),
        )
        cq.exporters.export(
            shape, str(meshes / (name + ".stl")), tolerance=0.03, angularTolerance=0.08
        )
    tool = RigidTool(
        com.tolist(),
        tensor[(0, 1, 2, 0, 0, 1), (0, 1, 2, 1, 2, 2)].tolist(),
        PILOT,
        bounds(pad),
        boxes,
    )
    spindle = Layout((("joint", 0),), float(sum(mass)), com[2], rigid_tool=tool)
    (HERE / "spindle.json").write_text(json.dumps(spindle.to_spec(), indent=2) + "\n")
    assembly.export(str(CAD / "installed-flag.step"))
    master = cq.importers.importStep(str(ROOT / "generated/joint.step")).val()
    full = cq.Assembly(name="Index-station")
    full.add(master, name="Spindle")
    full.add(assembly, loc=location(transform(z=160)))
    full.export(str(CAD / "spindle.step"))
    # Exact nominal material comparison (threaded holes use the existing tap-drill model).
    interface = output_face(0).fuse(clock_pin())
    overlap = [
        interface.intersect(flag_shape.rotate((0, 0, 0), (0, 0, 1), a * 90)).Volume()
        for a in range(4)
    ]
    assert max(overlap) < 1e-5
    # Mesh the reopened plate for independent beam/triangle intersections at run time.
    vertices, triangles = flag_shape.tessellate(0.015, 0.06)
    np.savez_compressed(
        CAD / "flag-mesh.npz",
        vertices=np.array([p.toTuple() for p in vertices]),
        triangles=np.array(triangles),
    )
    receipt = dict(
        mass_kg=float(sum(mass)),
        center_mm=com.tolist(),
        inertia_kgm2=tensor.tolist(),
        tool_parts=len(parts),
        flag_volume_mm3=flag_shape.Volume(),
        assembly=spindle.identity,
        quarter_turn_overlap_mm3=overlap,
        engagement_mm=8.4,
        driver_access_diameter_mm=12,
        mesh_triangles=len(triangles),
    )
    (CAD / "fit.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("meshes", type=Path)
    build(cli.parse_args().meshes)
