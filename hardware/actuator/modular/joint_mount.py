"""Build and inspect the TA90-A first-article joint with male-ended standoffs."""

import argparse
import csv
import hashlib
import json
import math
from itertools import combinations
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import (
    AL,
    STEEL,
    bolt_circle,
    clock_pin,
    disc,
    elbow,
    joint,
    link,
    location,
    ring,
)
from chd_primitive_placement import centers
from check_fit import overlap
from kit import EXITS, Layout, POST_MOUNT as MOUNT_REVISION
from seam_inventory import write_inventory
from seam_service_cad import bbox, nearby, seated

BASE_Z, RING_Z, SEAT_Z = 10.0, 107.0, 117.0


def screw(diameter, length, seat, plate_exit, upward=False):
    """Nominal round shank and minor-diameter thread gauge, with socket recess."""
    r = diameter / 2
    head_r = {5: 4.25, 6: 5.0}[diameter]
    drive_af = {5: 4.0, 6: 5.0}[diameter]
    screw = (
        disc(head_r, 0, diameter)
        .fuse(
            disc(r, -plate_exit, plate_exit),
            disc(r - 0.55, -length, length - plate_exit),
        )
        .clean()
    )
    recess = (
        cq.Workplane("XY")
        .workplane(offset=diameter / 2)
        .polygon(6, 2 * drive_af / math.sqrt(3))
        .extrude(diameter)
        .val()
    )
    screw = screw.cut(recess)
    if upward:
        screw = screw.rotate((0, 0, 0), (1, 0, 0), 180)
    return screw.translate((0, 0, seat))


def produced_parts():
    raw = joint()
    parts = {name: v for name, v in raw.items() if not name.startswith("post-")}
    motor, density = parts["drive-envelope"]
    nose = motor.intersect(disc(35, 141.5, 10))
    parts["drive-envelope"] = (motor.cut(nose).clean(), density)
    parts["drive-nose"] = (nose.clean(), density)
    mount = bolt_circle(ring(76, 54.04, RING_Z, 10), 106, 12, 59, 2.1, 6, 0)
    parts["mount-ring"] = (bolt_circle(mount, 106, 12, 68, 2.5, 4, 45), AL)
    # The M6 male thread is represented at the minor-diameter gauge in the
    # tapped ring. The separate major-envelope bore check exercises engagement.
    post = disc(6, BASE_Z, 97).cut(disc(2.5, BASE_Z - 1, 16))
    for x in (-8, 5):
        post = post.cut(cq.Solid.makeBox(3, 16, 12, cq.Vector(x, -8, 91)))
    post = post.fuse(disc(2.25, 107, 0.8), disc(2.45, 107.8, 7.7)).clean()
    lower = screw(6, 20, -1.6, 11.6, upward=True)
    for i, center in enumerate(centers(4, 68, 45), 1):
        for name, solid in [
            ("post", post),
            ("rear-screw", lower),
            ("rear-washer", ring(6, 3.2, -1.6, 1.6)),
        ]:
            parts[f"{name}-{i}"] = (solid.translate(center), STEEL)
    for i, center in enumerate(centers(6, 59, 0), 1):
        parts[f"housing-screw-{i}"] = (screw(5, 20, 130, 13).translate(center), STEEL)
        parts[f"housing-washer-{i}"] = (ring(5, 2.65, 129, 1).translate(center), STEEL)
    for i, center in enumerate(centers(6, 30, 90), 1):
        parts[f"rotor-screw-{i}"] = (screw(5, 12, 154.5, 4.5).translate(center), STEEL)
    parts["joint-key"] = (clock_pin().moved(location(EXITS["joint"])), STEEL)
    return parts


def moving_piece(name):
    return name in ("output-adapter", "drive-nose", "joint-key") or name.startswith(
        "rotor-screw-"
    )


def mass_profile(parts):
    groups = {"fixed": {}, "moving": {}}
    explicit_hardware_kg = 0.0
    for name, (solid, density) in sorted(parts.items()):
        mass = solid.Volume() * density * 1e-9
        groups["moving" if moving_piece(name) else "fixed"][name] = dict(
            mass_kg=round(mass, 12),
            center_m=(
                np.round(np.asarray(solid.Center().toTuple()) * 0.001, 11)
            ).tolist(),
            inertia_kgm2=np.round(
                np.asarray(cq.Shape.matrixOfInertia(solid)) * density * 1e-15, 13
            ).tolist(),
        )
        if "screw-" in name or "washer-" in name:
            explicit_hardware_kg += mass
    return dict(
        revision=MOUNT_REVISION,
        **groups,
        remaining_joint_allowance_kg=round(0.35 - explicit_hardware_kg, 12),
    )


def inspect(parts):
    motor = parts["drive-envelope"][0]
    plate = parts["mount-ring"][0]
    controls = []
    for center in centers(4, 68, 45):
        old_washer = ring(6, 3.2, 117, 1.6).translate(center)
        old_head = screw(6, 16, 118.6, 11.6).translate(center)
        controls.append(
            dict(
                washer_overlap_mm3=overlap(old_washer, motor),
                screw_overlap_mm3=overlap(old_head, motor),
            )
        )
    if min(min(row.values()) for row in controls) < 10:
        raise ValueError("historical motor collision not reproduced")
    boxes = {n: bbox(s) for n, (s, _) in parts.items()}
    peak = 0.0
    for name, (s, _) in parts.items():
        if not s.isValid() or len(s.Solids()) != 1:
            raise ValueError("invalid solid " + name)
    for a, b in combinations(parts, 2):
        if nearby(boxes[a], boxes[b], 0.001):
            v = overlap(parts[a][0], parts[b][0])
            if v > 1e-4:
                raise ValueError(f"{a} and {b} overlap by {v} mm3")
            peak = max(peak, v)
    tips = []
    contacts = []
    for i, c in enumerate(centers(4, 68, 45), 1):
        p = parts[f"post-{i}"][0]
        if overlap(disc(2.49, 107, 10).translate(c), plate) > 1e-6:
            raise ValueError("tap minor bore obstructed")
        # A major-diameter plug must intersect the tap-drill model over the full seat.
        major = overlap(disc(3, 107.8, 7.7).translate(c), plate)
        if abs(major - 7.7 * math.pi * (3**2 - 2.5**2)) > 1e-5:
            raise ValueError("missing material for the upper thread")
        top = p.BoundingBox().zmax
        tips.append(SEAT_Z - top)
        # Confirm the post shoulder below the ring is an actual mating surface.
        contact = p.intersect(plate.translate((0, 0, -0.01))).Volume() / 0.01
        if contact < 85:
            raise ValueError("insufficient modeled shoulder seat")
        contacts.append(contact)
    # The motor enters along -Z. Enclose the entire path from 150 mm above
    # its seated position using the actual stepped external radii.
    travel = 150.0
    passing = (
        disc(53, 34.5, 82.5 + travel)
        .fuse(
            disc(64, 117, 12 + travel),
            disc(52.5, 129, 15.5 + travel),
            disc(35, 144.5, 5.5 + travel),
        )
        .clean()
    )
    fixed = [
        parts[n][0]
        for n in parts
        if n.startswith(("post-", "rear-screw-", "rear-washer-"))
    ]
    if any(overlap(passing, s) > 1e-5 for s in [plate, *fixed, parts["rear-plate"][0]]):
        raise ValueError("drive insertion obstructed")
    wrench_margin = []
    for i, c in enumerate(centers(4, 68, 45), 1):
        sweep = disc(75, 94, 6).translate(c)
        others = [parts[f"post-{j}"][0] for j in range(1, 5) if j != i]
        wrench_margin.append(min(sweep.distance(s) for s in [plate, *others]))
    return dict(
        motor_insertion_stroke_mm=travel,
        minimum_wrench_sweep_clearance_mm=min(wrench_margin),
        legacy_interferences=controls,
        solids=len(parts),
        max_material_overlap_mm3=peak,
        min_tip_recess_mm=min(tips),
        min_shoulder_contact_mm2=min(contacts),
        upper_thread_gauge_length_mm=7.7,
        rear_screw_penetration_mm=8.4,
        rear_full_tap_depth_mm=12,
    )


def export(out, layout):
    out.mkdir(parents=True, exist_ok=True)
    inventory = out / "configured-bom.csv"
    if layout.joint_mount != MOUNT_REVISION:
        raise ValueError("select the first-article joint mount in the layout manifest")
    parts = produced_parts()
    result = inspect(parts)
    if mass_profile(parts) != layout.mount_properties:
        raise ValueError("joint CAD differs from registered inertia profile")
    write_inventory(layout, inventory)
    templates = {
        k: {k: (fn(), AL), k + "-key": (clock_pin().moved(location(EXITS[k])), STEEL)}
        for k, fn in [("link", link), ("elbow", elbow)]
    }
    templates["joint"] = parts
    joint_assy = cq.Assembly(name="Male-ended post joint")
    for k, (s, _) in parts.items():
        joint_assy.add(s, name=k)
    joint_assy.export(str(out / "joint.step"))
    for key in ("mount-ring", "post-1"):
        shape = parts[key][0]
        if key == "post-1":
            shape = shape.translate(
                tuple(-c for c in next(centers(4, 68, 45)))
            ).translate((0, 0, -BASE_Z))
        cq.exporters.export(shape, str(out / (key + ".step")))
    arm = cq.Assembly(name="First-article structure")
    frames, _ = layout.frames([0] * layout.axes)
    fastening = sorted(seated().Solids(), key=lambda s: s.Volume(), reverse=True)
    count = 0
    mesh = {}
    for k, shapes in templates.items():
        for n, (s, _) in shapes.items():
            verts, faces = s.tessellate(0.1, 0.18)
            mesh[k + "/" + n + " vertices"] = np.asarray([v.toTuple() for v in verts])
            mesh[k + "/" + n + " faces"] = np.asarray(faces)
    for n, s in zip(("screw", "washer"), fastening, strict=True):
        verts, faces = s.tessellate(0.08, 0.14)
        mesh["seam/" + n + " vertices"] = np.asarray([v.toTuple() for v in verts])
        mesh["seam/" + n + " faces"] = np.asarray(faces)
    placements = []
    for i, ((kind, _), frame) in enumerate(zip(layout.modules, frames, strict=True), 1):
        for n, (s, _) in templates[kind].items():
            label = f"{i:02d}-{kind}-{n}"
            arm.add(s, name=label, loc=location(frame))
            placements.append((label, kind + "/" + n, frame.tolist()))
            count += 1
        if i > 1:
            for j, xy in enumerate(centers(4, 40, 45), 1):
                T = frame.copy()
                T[:3, 3] += frame[:3, :3] @ xy
                for n, s in zip(("screw", "washer"), fastening, strict=True):
                    label = f"seam-{i - 1}-{j}-{n}"
                    arm.add(s, name=label, loc=location(T))
                    count += 1
                    placements.append((label, "seam/" + n, T.tolist()))
    path = out / "structure.step"
    arm.export(str(path))
    reloaded = cq.importers.importStep(str(path)).val()
    with inventory.open() as f:
        bom_count = sum(
            int(r["Quantity or mounting stations"])
            for r in csv.DictReader(f)
            if r["Item"] not in ("Anchor to first module", "Last module to tool")
        )
    if (
        len(reloaded.Solids()) != count
        or count != bom_count + layout.axes
        or not reloaded.isValid()
    ):
        raise ValueError("configured STEP or BOM count differs")
    np.savez_compressed(out / "mesh.npz", **mesh)
    (out / "placement.json").write_text(
        json.dumps(placements, separators=(",", ":")) + "\n"
    )
    result.update(
        revision=MOUNT_REVISION,
        layout=layout.identity,
        structure_solids=count,
        bom_parts=bom_count,
        commercial_drive_subassemblies=layout.axes,
        assembly_step_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    (out / "fit.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("layout", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    export(a.out, Layout.read(a.layout))
