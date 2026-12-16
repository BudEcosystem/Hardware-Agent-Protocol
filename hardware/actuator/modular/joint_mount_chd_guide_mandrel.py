"""Bench gauge for applying a transverse load through the hidden station guide land."""

import csv
import hashlib
import json
from itertools import combinations
from pathlib import Path

import cadquery as cq
import numpy as np

from pickup_guide_geometry import LAND_CENTER

HERE = Path(__file__).resolve().parent
POST = HERE / "generated/post-mount"
SRC = POST / "positioning/station-guide/guided-station.step"
DEST = POST / "chd-20/bearing-loads/guide-calibration"
V = cq.Vector
Z = 236
FRONT, REAR = -42.0, -72.0


def pin(x, radius, length):
    return cq.Solid.makeCylinder(radius, length, V(x, 0, Z - length / 2), V(0, 0, 1))


def load_pin(x):
    solid = pin(x, 1.5, 32)
    for offset in (-15.0, 15.0):
        hole = cq.Solid.makeCylinder(0.45, 4, V(x, -2, Z + offset), V(0, 1, 0))
        solid = solid.cut(hole)
    return solid.clean()


def load_fork(x, direction):
    def block(ystart, yend, zstart, zend):
        return cq.Solid.makeBox(
            9, yend - ystart, zend - zstart, V(x - 4.5, ystart, Z + zstart)
        )

    cheeks = block(-4, 12, -13.5, -10.3).fuse(block(-4, 12, 10.3, 13.5))
    fork = cheeks.fuse(block(12, 19, -13.5, 13.5)).cut(pin(x, 1.525, 28))
    tap = cq.Solid.makeCylinder(1.65, 9, V(x, 11, Z), V(0, 1, 0))
    fork = fork.cut(tap).clean()
    return fork if direction == 1 else fork.rotate((x, 0, Z), (x, 0, Z + 1), 180)


def main():
    # All dimensions share the guide station's arbor face and radial axis.
    profile = [
        (-82, 0),
        (-82, 9.5),
        (-81.5, 10),
        (-35.5, 10),
        (-35, 9.5),
        (-35, 5.999),
        (-19.8, 5.999),
        (-19.5, 5.699),
        (-19.5, 0),
    ]
    body = (
        cq.Workplane("XY")
        .polyline(profile)
        .close()
        .revolve(360, (0, 0), (1, 0))
        .val()
        .translate((0, 0, Z))
    )
    for x in (FRONT, REAR):
        body = body.cut(pin(x, 1.515, 24))
    body = body.clean()
    parts = {
        "mandrel": body,
        "near-pin": load_pin(FRONT),
        "near-fork": load_fork(FRONT, 1),
        "far-pin": load_pin(REAR),
        "far-fork": load_fork(REAR, -1),
    }
    # The production pickup is removed; retain every fixed component by STEP name.
    archive = cq.Assembly.load(str(SRC))
    fixed = {
        k: v.obj
        for k, v in archive.objects.items()
        if isinstance(v.obj, cq.Shape) and k != "socket"
    }
    assert {"arbor", "post", "liner", "yoke"}.issubset(fixed) and len(
        fixed
    ) == 13, list(fixed)
    base = cq.Compound.makeCompound(list(fixed.values()))
    whole = cq.Assembly()
    for name, s in {**fixed, **parts}.items():
        whole.add(s, name=name)
    cq.exporters.export(body, str(DEST / "gauge-mandrel.step"))
    cq.exporters.export(parts["near-fork"], str(DEST / "load-fork.step"))
    cq.exporters.export(parts["near-pin"], str(DEST / "load-pin.step"))
    whole.save(str(DEST / "gauge-station.step"))
    reopened = cq.importers.importStep(str(DEST / "gauge-station.step")).val()
    assert reopened.isValid() and len(reopened.Solids()) == len(fixed) + len(parts)
    standalone = cq.importers.importStep(str(DEST / "gauge-mandrel.step")).val()
    assert standalone.isValid() and abs(standalone.Volume() - body.Volume()) < 1e-4
    sample = body.rotate((0, 0, Z), (0, 1, Z), 90)
    box = sample.BoundingBox()
    sample = sample.translate(
        (-(box.xmin + box.xmax) / 2, -(box.ymin + box.ymax) / 2, -box.zmin)
    )
    cq.exporters.export(
        sample,
        str(DEST / "gauge-mandrel-fit.stl"),
        tolerance=0.018,
        angularTolerance=0.06,
    )
    fork = parts["near-fork"].rotate((FRONT, 0, Z), (FRONT, 1, Z), 90)
    b = fork.BoundingBox()
    fork = fork.translate((-(b.xmin + b.xmax) / 2, -(b.ymin + b.ymax) / 2, -b.zmin))
    cq.exporters.export(
        fork, str(DEST / "load-fork-fit.stl"), tolerance=0.018, angularTolerance=0.06
    )
    meshes = {}
    for name, part in parts.items():
        verts, faces = part.tessellate(0.018, 0.06)
        meshes[name + "_v"] = np.array([v.toTuple() for v in verts])
        meshes[name + "_f"] = np.array(faces)
    np.savez_compressed(DEST / "mandrel-mesh.npz", **meshes)
    overlap = max(p.intersect(base).Volume() for p in parts.values())
    assert overlap < 1e-6
    for first, second in combinations(parts.values(), 2):
        assert first.intersect(second).Volume() < 1e-6
    assert parts["near-fork"].distance(body) > 0.2999
    checks = {}
    for name in ("arbor", "yoke", "liner"):
        checks[name] = body.distance(fixed[name])
    assert checks["arbor"] >= 1.49999 and 0.0409 < checks["liner"] < 0.0411
    rays = []
    for x in (-31.5, -20.5):
        for sign in (-1, 1):
            normal = np.array([0, sign, 1]) / np.sqrt(2)
            start = np.array([x, 0.0, Z]) + normal * 5.999
            ray = cq.Solid.makeCylinder(0.25, 55, V(*start), V(*normal))
            margin = ray.distance(base)
            assert margin > 0.2
            rays.append(
                dict(axial_x_mm=x, view=normal.tolist(), fixture_clearance_mm=margin)
            )
    # Ø9 axial fork width, max radius sqrt(19²+13.5²), plus 0.25 mm lateral travel.
    pin_margin = []
    for x in (FRONT, REAR):
        envelope = cq.Solid.makeCylinder(23.60, 9, V(x - 4.5, 0, Z), V(1, 0, 0))
        pin_margin.append(envelope.distance(base))
    assert min(pin_margin) > 7
    factor = (LAND_CENTER - REAR) / (FRONT - REAR)
    with (DEST / "mandrel-loads.csv").open("w", newline="") as out:
        w = csv.writer(out)
        w.writerow(
            ["net_load_n", "front_pin_n", "rear_pin_n", "resulting_moment_at_land_n_mm"]
        )
        for net in (5, 7, 10, 15, 17, 20):
            f1, f2 = net * factor, net * (1 - factor)
            moment = f1 * (FRONT - LAND_CENTER) + f2 * (REAR - LAND_CENTER)
            assert abs(moment) < 1e-12
            w.writerow([net, f1, f2, moment])
    audit = dict(
        station_step_sha256=hashlib.sha256(SRC.read_bytes()).hexdigest(),
        fixed_components=len(fixed),
        gauge_assembly_solids=len(reopened.Solids()),
        mandrel_volume_mm3=body.Volume(),
        minimum_centered_distance_mm=checks,
        fork_and_pin_swept_envelope_clearance_mm=pin_margin,
        nominal_overlap_mm3=overlap,
        optical_witness_rays=rays,
        land_center_mm=LAND_CENTER,
        front_force_factor=factor,
        rear_force_factor=1 - factor,
        physical_calibration=False,
    )
    (DEST / "mandrel-readback.json").write_text(json.dumps(audit, indent=2) + "\n")


if __name__ == "__main__":
    main()
