"""Fit the production-form pickup socket to the mounted CHD-25 bench model."""

import csv
from hashlib import sha256
import json

import cadquery as cq
import numpy as np
from cad import location
from joint_mount import centers, screw
from joint_mount_chd25_layout import Fitted25, OUT
from joint_mount_chd_installed_fasteners import (
    OUT as INSTALLED20,
    intersects,
    nearby,
    parts,
)
from joint_mount_chd_pickup_properties import tensor
from kit import ROOT, FACE_R
from rigid_tool import RigidTool


def run():
    out = OUT / "pickup"
    out.mkdir(exist_ok=True)
    foundation = OUT / "foundation"
    assembled = foundation / "six-axis-on-base.step"
    layout = Fitted25.read(OUT / "six-axis.json")
    angles = json.loads((OUT / "cad-readback.json").read_bytes())["pose_deg"]
    _, tcp = layout.frames(angles)
    frame = location(tcp)
    body = parts(assembled)
    socket_path = ROOT / "workcell/direct_access/mechanical/pickup.step"
    tool = cq.importers.importStep(str(socket_path)).val()
    screws = {
        f"Pickup M6x12 {i}": screw(6, 12, 3.5, 3.5).translate(xy)
        for i, xy in enumerate(centers(4, 40, 45), 1)
    }
    new = {"Terminal socket": tool, **screws}
    props = json.loads((INSTALLED20 / "pickup-properties.json").read_bytes())
    mass = np.array(
        [
            s.Volume() * d
            for s, d in zip(new.values(), [2.81e-6, *[7.85e-6] * 4], strict=True)
        ]
    )
    center = np.average(
        [s.Center().toTuple() for s in new.values()], axis=0, weights=mass
    )
    inertia = np.zeros((3, 3))
    for (_, s), mi in zip(new.items(), mass, strict=True):
        dr = np.array(s.Center().toTuple()) - center
        inertia += (
            mi / s.Volume() * tensor(s) + mi * (dr @ dr * np.eye(3) - np.outer(dr, dr))
        ) * 1e-6
    np.testing.assert_allclose(inertia, props["inertia_kgm2"], rtol=1e-8, atol=1e-12)
    np.testing.assert_allclose(center, props["center_mm"], atol=1e-7)
    np.testing.assert_allclose(mass, props["component_mass_kg"], atol=1e-10)
    cnt = 0
    for name, s in new.items():
        placed = s.moved(frame)
        box = placed.BoundingBox()
        for other, (ob, _) in body.items():
            if nearby(box, ob.BoundingBox()):
                cnt += 1
                if intersects(placed, ob) > 1e-5:
                    raise ValueError((name, other))
        body[name] = (placed, None)
    hub = body["11-joint-rotor-adapter"][0].moved(frame.inverse)
    assert hub.distance(tool) < 1e-6
    # Translate a seated screw head sideways into the counterbore, and misclock
    # the keyed plate relative to the real wrist. Both errors must be visible.
    assert all(
        s.distance(tool) < 1e-5 and intersects(s.translate((2, 0, 0)), tool) > 1
        for s in screws.values()
    )
    key = body["11-joint-joint-key"][0].moved(frame.inverse)
    wrong = intersects(tool.rotate((0, 0, 0), (0, 0, 1), 45), key)
    assert wrong > 1
    target = out / "six-axis-with-pickup.step"
    a = cq.Assembly(name="Mounted six-axis microscope pickup")
    for name, (s, _) in body.items():
        a.add(s, name=name)
    a.export(str(target))
    read = parts(target)
    assert read.keys() == body.keys() and len(read) == 318
    for name, (s, _) in read.items():
        ref = body[name][0]
        assert (
            len(s.Solids()) == 1
            and (s.Center() - ref.Center()).Length < 1e-6
            and abs(s.Volume() - ref.Volume()) < 1e-4
        )
    meshes = {}
    for name in new:
        v, f = read[name][0].tessellate(0.05, 0.11)
        meshes[name + " v"] = np.array([p.toTuple() for p in v])
        meshes[name + " f"] = np.array(f)
    np.savez_compressed(out / "pickup-mesh.npz", **meshes)
    with (
        (foundation / "six-axis-mounted-bom.csv").open() as src,
        (out / "six-axis-pickup-bom.csv").open("w") as dst,
    ):
        w = csv.writer(dst)
        w.writerows(csv.reader(src))
        w.writerow(
            [
                "microscope pickup",
                "Pickup socket",
                1,
                "each",
                "yes",
                "Machined 7075-T6, double-D blind socket. See pickup.step.",
            ]
        )
        w.writerow(
            [
                "microscope pickup",
                "Pickup attachment screws",
                4,
                "each",
                "yes",
                "M6 × 12 socket head. Nominal 8.5 mm penetration; gauge actual usable threads and bottom clearance.",
            ]
        )
    boxes = [
        [-FACE_R, -FACE_R, 0, FACE_R, FACE_R, 10],
        [-5, -5, 10, 5, 5, 35],
        [-6, -6, 35, 6, 6, 50],
    ]
    covers = [
        cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0))
        for x0, y0, z0, x1, y1, z1 in boxes
    ]
    assert tool.cut(covers[0].fuse(*covers[1:])).Volume() < 1e-6
    rigid = RigidTool(
        center.tolist(),
        inertia[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]].tolist(),
        [0, 0, 50],
        boxes[0],
        boxes[1:],
    )
    fitted = Fitted25(
        layout.modules,
        float(mass.sum()),
        float(center[2]),
        joint_mount=layout.joint_mount,
        rigid_tool=rigid,
    )
    (out / "assembly.json").write_text(json.dumps(fitted.to_spec(), indent=2) + "\n")
    assert Fitted25.read(out / "assembly.json").identity == fitted.identity
    result = dict(
        tool_configuration=fitted.identity,
        assembly=layout.identity,
        solid_count=len(read),
        reference_pose_deg=angles,
        flange_mm=tcp.tolist(),
        source_sha256={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in [assembled, socket_path, target]
        },
        exact_overlap_checks=cnt,
        wrong_clock_interference_mm3=wrong,
        tool_mass_kg=float(mass.sum()),
        center_mm=center.tolist(),
        inertia_kgm2=inertia.tolist(),
        socket_mouth_z_mm=tool.BoundingBox().zmax,
    )
    (out / "pickup-fit.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
