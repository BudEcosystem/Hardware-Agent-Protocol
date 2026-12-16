"""Generate the axial camera installation and check its cable against imported TA90-A solids."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

import cadquery as cq
from cad import OUT, bolt_circle, clock_pin, disc, input_face, location, output_face
from camera_cable import AxialCameraCable
from check_fit import overlap
from kit import ELBOW_MM, Layout, ROOT

DEST = OUT / "camera-wrist"
R = AxialCameraCable.diameter_mm / 2
LAYOUT = Layout.read(ROOT / "layouts/camera-wrist.json")


def adapters():
    foot = output_face(0).fuse(disc(70, -10, 10).cut(disc(47, -11, 12))).clean()
    foot = bolt_circle(foot, -11, 12, 58, 2.5, 4, 0)  # M6 fixture screws from below
    terminal = bolt_circle(input_face(), 3, 8, 27, 1.65, 4, 0)  # M4 accessory taps
    for x in (-9, 9):
        foot = foot.cut(disc(1.25, -11, 8, (x, -9)))
        terminal = terminal.cut(disc(1.25, 3, 8, (x, -9)))
    return foot.clean(), terminal.clean()


def clamp_parts():
    # Local Z points along the cable. Parts are machined at the 1 mm assembly split.
    jacket = disc(5.75, -8, 16)
    liner = jacket.cut(disc(R, -9, 18))
    parts = {}
    for name, y0 in (("saddle", -11), ("cap", 0.5)):
        blank = cq.Solid.makeBox(36, 10.5, 16, cq.Vector(-18, y0, -8))
        half = blank.cut(jacket)
        parts["liner-" + name] = liner.intersect(blank)
        for x in (-13, 13):
            # M3 clearance from the cap, matching tap drills from the split in the saddle.
            hole = cq.Solid.makeCylinder(
                1.7 if name == "cap" else 1.25,
                12,
                cq.Vector(x, y0 - 0.5, 0),
                cq.Vector(0, 1, 0),
            )
            half = half.cut(hole)
        if name == "saddle":
            for x in (-9, 9):
                half = half.cut(disc(1.7, -9, 18, (x, -9)))
        parts[name] = half.clean()
    return parts


def elbow_probe(radius):
    # Centered tangential circular fillet between two axial lines in the XZ plane.
    start = cq.Vector(0, 0, -100)
    p = cq.Vector(0, 0, ELBOW_MM - radius)
    mid = cq.Vector(
        radius * (1 - math.sqrt(0.5)), 0, ELBOW_MM - radius + radius * math.sqrt(0.5)
    )
    q = cq.Vector(radius, 0, ELBOW_MM)
    route = cq.Wire.assembleEdges(
        [
            cq.Edge.makeLine(start, p),
            cq.Edge.makeThreePointArc(p, mid, q),
            cq.Edge.makeLine(q, cq.Vector(160, 0, ELBOW_MM)),
        ]
    )
    section = cq.Wire.makeCircle(R, start, cq.Vector(0, 0, 1))
    return cq.Solid.sweep(section, [], route)


def installed_screws(base):
    # Head underside is the local origin, +Z points into the joint. Model a tap-drill
    # core inside engaged threads so intended flank contact is excluded from clash tests.
    def screw(grip, length):
        return (
            disc(2.75, -3, 3)
            .fuse(disc(1.5, 0, grip), disc(1.2, grip, length - grip))
            .clean()
        )

    out = {}
    for i, x in enumerate((-13, 13)):
        out[f"closure-{i + 1}"] = (
            screw(11.5, 18).rotate((0, 0, 0), (1, 0, 0), 90).translate((x, 11, 0))
        )
    for i, x in enumerate((-9, 9)):
        s = screw(16, 22)
        if not base:
            s = s.rotate((0, 0, 0), (1, 0, 0), 180)
        out[f"mount-{i + 1}"] = s.translate((x, -9, -8 if base else 8))
    return out


def build(meshes):
    DEST.mkdir(exist_ok=True)
    meshes.mkdir(parents=True, exist_ok=True)
    frames, tip = LAYOUT.frames([0])
    length = float(tip[2, 3])
    foot, terminal = adapters()
    accessories = dict(base=foot, terminal=terminal, **clamp_parts())
    assembly = cq.Assembly(name="TA90-A-axial-camera-wrist")
    parts = {}
    for i, ((kind, _), frame) in enumerate(zip(LAYOUT.modules, frames)):
        shape = (
            cq.importers.importStep(str(OUT / (kind + ".step")))
            .val()
            .moved(location(frame))
        )
        assembly.add(shape, name=f"{i + 1}-{kind}")
        parts[str(i + 1)] = shape
    for name, shape in accessories.items():
        cq.exporters.export(shape, str(meshes / (name + ".stl")), tolerance=0.04)
        cq.exporters.export(shape, str(DEST / (name + ".step")))
        assert shape.isValid() and len(shape.Solids()) == 1
    parts["base"] = foot
    parts["fixture-key"] = clock_pin()
    cq.exporters.export(parts["fixture-key"], str(meshes / "fixture-key.stl"))
    parts["terminal"] = terminal.translate((0, 0, length))
    for name in ("base", "terminal", "fixture-key"):
        assembly.add(parts[name], name=name)
    grips = {}
    for label, z in (("fixed", -18), ("turning", length + 18)):
        screws = installed_screws(label == "fixed")
        for name, shape in screws.items():
            cq.exporters.export(shape, str(meshes / (label + "-" + name + ".stl")))
        for name, shape in {**clamp_parts(), **screws}.items():
            item = label + "-" + name
            grips[item] = shape.translate((0, 0, z))
            assembly.add(grips[item], name=item)
    cable = disc(R, -36, length + 72)
    assembly.add(
        cable, name="camera-cable-jacket-envelope", color=cq.Color(0.14, 0.30, 0.48)
    )
    path = DEST / "camera-wrist.step"
    assembly.export(str(path))
    result = cq.importers.importStep(str(path)).val()
    bounds = result.BoundingBox()
    all_parts = {**parts, **grips, "cable": cable}
    # STEP files are assemblies of touching solids. Compare components across every interface.
    clashes = [
        overlap(s, t)
        for i, s in enumerate(all_parts.values())
        for t in list(all_parts.values())[i + 1 :]
    ]
    clearance = min(shape.distance(cable) for shape in parts.values())
    off_axis = overlap(parts["1"], cable.translate((6, 0, 0)))
    elbow = cq.importers.importStep(str(OUT / "elbow.step")).val()
    bends = {
        str(radius): overlap(elbow, elbow_probe(radius))
        for radius in (10.0, 5 * 2 * R, 10 * 2 * R)
    }
    assert max(clashes) < 1e-4 and abs(clearance - (9 - R)) < 1e-5 and off_axis > 1
    assert bends["10.0"] < 1e-4 and min(bends[str(10 * R)], bends[str(20 * R)]) > 1
    assert len(result.Solids()) == sum(len(s.Solids()) for s in all_parts.values())
    masses = {
        k: 1e-9 * s.Volume() * (1200 if "liner" in k else 2700)
        for k, s in accessories.items()
    }
    installed = sum(masses.values()) - masses["base"]
    report = dict(
        assembly=LAYOUT.identity,
        module_span_mm=length,
        credited_free_mm=AxialCameraCable.for_layout(LAYOUT).free_mm,
        centerline_length_between_outer_grip_faces_mm=length + 52,
        outer_grip_face_z_mm=[-26, length + 26],
        native_solids=len(result.Solids()),
        bounds_mm=[[bounds.xmin,bounds.ymin,bounds.zmin],[bounds.xmax,bounds.ymax,bounds.zmax]],
        step_sha256=sha256(path.read_bytes()).hexdigest(),
        min_module_or_adapter_to_jacket_mm=clearance,
        biggest_pair_overlap_mm3=max(clashes),
        offset_6_mm_jacket_interference_mm3=off_axis,
        elbow_centered_fillet_interference_mm3=bends,
        accessory_mass_kg=masses,
        terminal_machined_and_liner_mass_kg=installed,
        terminal_screw_envelope_mass_kg=sum(
            s.Volume() for s in installed_screws(False).values()
        )
        * 7850e-9,
    )
    (DEST / "cad-readback.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--meshes", type=Path, required=True)
    build(p.parse_args().meshes)
