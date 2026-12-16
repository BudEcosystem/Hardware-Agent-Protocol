"""Dimension a removable comparator foot and inspect both post specimens in the joint ring."""

import argparse
import csv
import json
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import disc, ring
from check_fit import overlap
from joint_mount import centers, produced_parts, SEAT_Z


def write(folder):
    folder.mkdir(parents=True, exist_ok=True)
    parts = produced_parts()
    plate = parts["mount-ring"][0]
    # Use one axial datum for both calibration and the ring. The 8 mm
    # instrument stem is held by its own external stand. The foot seats on
    # the work and the stem shoulder sets its insertion into the adapter.
    foot = (
        ring(6.5, 1.4, 0, 2.5)
        .fuse(ring(2.3, 1.4, -0.5, 0.5), ring(6.5, 4.025, 2.5, 18))
        .clean()
    )
    stem = ring(4, 1.35, 2.5, 18).fuse(ring(6, 1.35, 20.5, 2.0)).clean()

    def plunger(depth):
        return disc(1.25, -depth, 35.0).clean()

    master = cq.Solid.makeBox(42, 20, 10, cq.Vector(-21, -10, -10))
    # Central bores accept the nose. Independent flat-bottom wells transfer
    # depth at three positions spanning the measurement range.
    steps = [0.8, 1.5, 7.0]
    for x, h in zip((-13, 0, 13), steps, strict=True):
        master = master.cut(disc(2.6, -h, h + 1, (x, 0)))
    for f, shape in (("foot.step", foot), ("reference-block.step", master)):
        cq.exporters.export(shape, str(folder / f))
    healthy = parts["post-1"][0]
    c = next(centers(4, 68, 45))
    defective = healthy.cut(
        cq.Solid.makeBox(30, 30, 15, cq.Vector(c[0] - 15, c[1] - 15, 110))
    )
    if not defective.isValid() or len(defective.Solids()) != 1:
        raise ValueError("invalid short specimen")
    verts, faces = defective.tessellate(0.1, 0.18)
    np.savez_compressed(
        folder / "short-specimen.npz",
        vertices=[v.toTuple() for v in verts],
        faces=faces,
    )
    readback = {}
    for name, part in (("nominal", healthy), ("short", defective)):
        top = max(
            f.Center().z
            for f in part.Faces()
            if f.geomType() == "PLANE" and abs(f.normalAt().z) > 0.9999
        )
        depth = SEAT_Z - top
        spans = []
        for dx, dy in ((0, 0), (0.12, 0), (-0.12, 0), (0, 0.12), (0, -0.12)):
            origin = (c[0] + dx, c[1] + dy, SEAT_Z)
            f = foot.translate(origin)
            tip = plunger(depth).translate(origin)
            if (
                max(overlap(f, s) for s in (plate, part, tip)) > 1e-5
                or overlap(tip, plate) > 1e-5
            ):
                raise ValueError("probe or foot obstructed")
            if tip.distance(part) > 1e-5 or overlap(tip, part) > 1e-5:
                raise ValueError("probe missed post")
            if overlap(tip.translate((0, 0, -0.02)), part) < 0.09:
                raise ValueError("edge contact instead of full probe tip")
            # The full annular landing must lie on the ring at every test offset.
            spans.append(overlap(f.translate((0, 0, -0.01)), plate) / 0.01)
        readback[name] = dict(
            depth_mm=depth, minimum_landing_mm2=min(spans), top_mm=top
        )
    for x, h in zip((-13, 0, 13), steps, strict=True):
        foot_at = foot.translate((x, 0, 0))
        pin = plunger(h).translate((x, 0, 0))
        if (
            max(overlap(master, s) for s in (foot_at, pin)) > 1e-5
            or pin.distance(master) > 1e-5
        ):
            raise ValueError("master step is inaccessible")
    # The reference block sits alongside the assembled gauge in the editable scene.
    meshes = {}
    poses = []
    for label, shape, offset in (
        ("Ring", plate, (0, 0, 0)),
        ("Nominal post", healthy, (0, 0, 0)),
        ("Comparator foot", foot, (*c[:2], SEAT_Z)),
        ("Stem envelope", stem, (*c[:2], SEAT_Z)),
        ("Probe", plunger(1.5), (*c[:2], SEAT_Z)),
        ("Reference block", master, (108, 0, SEAT_Z)),
    ):
        vertices, faces = shape.tessellate(0.06, 0.13)
        meshes[label + " vertices"] = [point.toTuple() for point in vertices]
        meshes[label + " faces"] = faces
        transform = np.eye(4)
        transform[:3, 3] = offset
        poses.append([label, label, transform.tolist()])
    np.savez_compressed(folder / "mesh.npz", **meshes)
    (folder / "placement.json").write_text(json.dumps(poses, indent=2) + "\n")
    a = cq.Assembly(name="Comparator on pre-motor ring")
    for n, s in (
        ("Ring", plate),
        ("Nominal post", healthy),
        ("Comparator foot", foot.translate((*c[:2], SEAT_Z))),
        ("Stem envelope", stem.translate((*c[:2], SEAT_Z))),
        ("Probe", plunger(1.5).translate((*c[:2], SEAT_Z))),
    ):
        a.add(s, name=n)
    step = folder / "comparative-depth.step"
    a.export(str(step))
    if len(cq.importers.importStep(str(step)).val().Solids()) != 5:
        raise ValueError("probe STEP assembly differs")
    readback.update(
        instance="01-joint-post-1",
        upper_relief_mm=0.8,
        stock_steps_mm=steps,
        tested_center_offset_mm=0.12,
        nominal_thread_envelope_mm=7.7,
        short_thread_envelope_mm=2.2,
    )
    (folder / "fit.json").write_text(json.dumps(readback, indent=2) + "\n")
    with (folder / "bom.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(("Item", "Qty", "Prototype geometry", "Qualification"))
        w.writerows(
            [
                (
                    "Comparator foot",
                    1,
                    "13 mm OD landing; 4.6 mm pilot x 0.5; 2.8 mm probe guide; 8.05 mm stem bore",
                    "Lap landing and inspect pilot; establish seating repeatability",
                ),
                (
                    "Comparator and external support",
                    1,
                    "8 mm stem envelope, 2.5 mm flat contact, 0.8 to 7 mm tested travel",
                    "Select actual indicator, extension and stand; calibrate offset, scale, linearity and force",
                ),
                (
                    "Reference block",
                    1,
                    "42 x 20 x 10 mm; 5.2 mm wells with 0.8, 1.5 and 7 mm calibrated depths",
                    "Measure each bottom to the common lapped datum with traceable uncertainty",
                ),
            ]
        )
    return readback


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    write(p.parse_args().folder)
