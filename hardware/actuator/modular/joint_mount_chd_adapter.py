"""Packaging model for a catalog CHD-20-100 in the TA90-A post-mounted joint."""

import csv
from itertools import combinations
import json
import math

import cadquery as cq
import numpy as np

from cad import AL, STEEL, bolt_circle, disc, output_face, ring
from check_fit import overlap
from joint_mount import centers, produced_parts
from kit import ROOT
from seam_service_cad import bbox, nearby

OUT = ROOT / "generated/post-mount/chd-20"
STATOR, ROTOR = 132.0, 136.5
REAR = ROTOR - 96.9


def cap_thread(d, z, length, interface):
    # Socket and shank nominal. Thread uses a minor-diameter gauge through the tap.
    head, hex_af, minor = {3: (2.75, 2.5, 1.20), 4: (3.5, 3, 1.60)}[d]
    drive = (
        cq.Workplane("XY")
        .workplane(offset=z + d / 2)
        .polygon(6, 2 * hex_af / math.sqrt(3))
        .extrude(d)
        .val()
    )
    return (
        disc(head, z, d)
        .cut(drive)
        .fuse(
            disc(d / 2, interface, z - interface),
            disc(minor, z - length, interface - z + length),
        )
        .clean()
    )


def build(*, ribbed=True):
    base = produced_parts()
    keep = ("post-", "rear-screw-", "rear-washer-")
    parts = {
        n: row
        for n, row in base.items()
        if n in ("rear-plate", "joint-key") or n.startswith(keep)
    }
    # The envelope excludes the unspecified rear connector. Its through-bore
    # uses the smaller published passage even where the face opening is Ø11.
    housing = bolt_circle(
        ring(36.5, 5, REAR, STATOR - REAR), STATOR - 6, 6.1, 31, 1.25, 8, 0
    )
    nose = ring(27.5, 5, STATOR, 3).fuse(ring(18, 5, STATOR + 3, 1.5)).clean()
    # The tapped rotor extends inside the housing. Separate internal material
    # for the CAD thread gauge only; internal structure and inertia are unknown.
    core = ring(18, 5, ROTOR - 8, STATOR - ROTOR + 8)
    housing = housing.cut(core)
    nose = bolt_circle(nose.fuse(core), ROTOR - 8, 8.1, 13.5, 1.65, 8, 22.5).clean()
    parts["CHD-housing-envelope"] = (housing, 0)
    parts["CHD-rotor-envelope"] = (nose, 0)
    carrier = ring(76, 27.7, STATOR, 7).fuse(ring(40.5, 36.55, STATOR - 1.5, 1.5))
    for x, y, _ in centers(4, 68, 45):
        carrier = carrier.fuse(disc(8, 107, 25, (x, y))).cut(
            disc(2.5, 106.9, 11.1, (x, y))
        )
    if ribbed:
        rib = cq.Solid.makeBox(27.5, 6, 15, cq.Vector(37.5, -3, 117))
        for angle in (45, 135, 225, 315):
            carrier = carrier.fuse(rib.rotate((0, 0, 0), (0, 0, 1), angle))
    parts["stator-carrier"] = (
        bolt_circle(carrier, 131.9, 7.2, 31, 1.7, 8, 0).clean(),
        AL,
    )
    hub = output_face(160).fuse(
        ring(21, 9, ROTOR, 150 - ROTOR), ring(21, 18.04, ROTOR - 1.1, 1.1)
    )
    hub = bolt_circle(hub, ROTOR - 0.1, 26, 13.5, 2.25, 8, 22.5)
    parts["rotor-adapter"] = (
        bolt_circle(hub, 150.5, 12, 13.5, 3.8, 8, 22.5).clean(),
        AL,
    )
    for label, d, pitch, phase, seat, length, face in [
        ("stator", 3, 31, 0, 139, 12, STATOR),
        ("rotor", 4, 13.5, 22.5, 150.5, 20, ROTOR),
    ]:
        screw = cap_thread(d, seat, length, face)
        for i, xyz in enumerate(centers(8, pitch, phase), 1):
            parts[f"{label}-screw-{i}"] = (screw.translate(xyz), STEEL)
    return parts


def check(parts):
    shape = {n: s for n, (s, _) in parts.items()}
    box = {n: bbox(s) for n, s in shape.items()}
    pairs = 0
    for a, b in combinations(shape, 2):
        if nearby(box[a], box[b], 0):
            v = overlap(shape[a], shape[b])
            assert v < 1e-5, (a, b, v)
            pairs += 1
    bore = disc(3.75, -3, 170)
    # Test the jacket subject to all fixed and moving hardware, including screw ends.
    jacket_gap = min(obj.distance(bore) for obj in shape.values())
    assert abs(jacket_gap - 1.25) < 1e-4
    # A tool is inserted along the full axis of each screw. The stator is
    # assembled before mounting the output hub. Rotor tools traverse its pilot.
    driver_clearances = {}
    for label, pitch, phase, r, seat in [
        ("rotor", 13.5, 22.5, 1.8, 154.5),
        ("stator", 31, 0, 1.5, 142),
    ]:
        obstacles = {
            n: s for n, s in shape.items() if not n.startswith(label + "-screw-")
        }
        if label == "stator":
            for n in list(obstacles):
                if n.startswith("rotor-") or n == "joint-key":
                    del obstacles[n]
        gaps = []
        for x, y, _ in centers(8, pitch, phase):
            tool = disc(r, seat + 0.001, 45, (x, y))
            gaps.append(min(tool.distance(s) for s in obstacles.values()))
        driver_clearances[label] = min(gaps)
        assert min(gaps) > 1
    # The rotating hub has an axisymmetric outer neck and underside. Full
    # revolutions clear the carrier using this conservative swept envelope.
    swept = ring(21, 18.04, 135.4, 1.1).fuse(
        ring(21, 9, 136.5, 13.5),
        ring(48, 9, 150, 10),
        ring(24, 9, 160, 2),
        ring(36, 32, 160, 3.5),
    )
    statics = [
        s
        for n, s in shape.items()
        if n == "stator-carrier" or n.startswith("stator-screw-")
    ]
    sweep_gap = min(swept.distance(s) for s in statics)
    assert sweep_gap > 6
    return dict(
        checked_close_pairs=pairs,
        all_solid_pairs=len(shape) * (len(shape) - 1) // 2,
        bare_jacket_radial_gap_mm=jacket_gap,
        driver_minimum_gaps_mm=driver_clearances,
        adapter_swept_clearance_to_carrier_hardware_mm=sweep_gap,
        engagement_mm={"stator": 5, "rotor": 6},
        blind_depth_reserve_mm={"stator": 1, "rotor": 2},
        rear_body_to_base_plate_mm=REAR - 10,
    )


def export():
    OUT.mkdir(parents=True, exist_ok=True)
    parts = build()
    result = check(parts)
    assembly = cq.Assembly(name="TA90-CHD20")
    arrays = {}
    masses = {}
    for n, (s, density) in parts.items():
        rgb = (
            (0.18, 0.24, 0.26)
            if n.startswith("CHD")
            else (0.75, 0.47, 0.18)
            if n == "rotor-adapter"
            else (0.35, 0.54, 0.59)
            if n == "stator-carrier"
            else (0.64, 0.68, 0.7)
        )
        assembly.add(s, name=n, color=cq.Color(*rgb))
        vertices, faces = s.tessellate(0.06, 0.13)
        arrays[n + "_v"] = np.array([v.toTuple() for v in vertices])
        arrays[n + "_f"] = np.array(faces)
        arrays[n + "_rgb"] = np.array(rgb)
        if density:
            masses[n] = dict(
                mass_kg=s.Volume() * density * 1e-9, cg_mm=s.Center().toTuple()
            )
        if n in ("stator-carrier", "rotor-adapter"):
            part_path = OUT / (n + ".step")
            cq.exporters.export(s, str(part_path))
            # Remesh a fresh STEP so the viewport tessellation cannot leave
            # unmatched boundary edges on tangent footprint arcs in the STL.
            part = cq.importers.importStep(str(part_path)).val()
            bed_z = 139 if n == "stator-carrier" else 162
            flat = part.rotate((0, 0, 0), (1, 0, 0), 180).translate((0, 0, bed_z))
            cq.exporters.export(
                flat,
                str(OUT / (n + "-fit.stl")),
                tolerance=0.025,
                angularTolerance=0.08,
            )
    assembly.save(str(OUT / "joint.step"))
    np.savez_compressed(OUT / "meshes.npz", **arrays)
    mass = sum(row["mass_kg"] for row in masses.values()) + 1.1
    result.update(
        solids=len(parts),
        bare_joint_mass_estimate_kg=mass,
        machined_and_fastener_parts=masses,
    )
    (OUT / "geometry.json").write_text(json.dumps(result, indent=2) + "\n")
    rows = [
        ("CHD-20-100", 1, "48 V integrated actuator, catalog envelope"),
        ("Rear plate", 1, "Existing post-mount input face"),
        ("Post", 4, "Existing male-ended post"),
        ("Rear M6 screw", 4, "Existing M6 x 20"),
        ("Rear washer", 4, "Existing M6 washer"),
        ("Clock pin", 1, "Existing diamond pin"),
        ("Stator carrier", 1, "6061-T6, machine from billet"),
        ("Rotor adapter", 1, "6061-T6, machine from billet"),
        ("Stator screw", 8, "M3 x 12 socket head, nominal dimensions"),
        ("Rotor screw", 8, "M4 x 20 socket head, nominal dimensions"),
    ]
    with (OUT / "bom.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Item", "Per rotary joint", "Four-axis arm", "Specification"])
        writer.writerows((n, q, 4 * q, s) for n, q, s in rows)
    print(
        {k: v for k, v in result.items() if k != "machined_and_fastener_parts"},
        flush=True,
    )


if __name__ == "__main__":
    export()
