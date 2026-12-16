"""Generate the three module STEP assemblies, inspection meshes and SI inertial data."""

import argparse
import json
from pathlib import Path
import math

import cadquery as cq
import numpy as np
from OCP.gp import gp_Trsf

from chd_face_cad import bolt_circle, disc, input_face, link, output_face, ring
from kit import (
    BOLT_R,
    ELBOW_MM,
    EXITS,
    FACE_R,
    FACE_T,
    KEY_R,
    JOINT_MM,
    LINK_MM,
    PILOT_H,
    PILOT_R,
    ROOT,
    THROAT_R,
    Layout,
    transform,
)

OUT = ROOT / "generated"
AL, STEEL = 2700.0, 7850.0  # kg/m³


def clock_pin():
    # Ground stem and integral relieved diamond head. Keep full tangential diameter.
    stem = disc(2, -7, 7, (KEY_R, 0))
    head = disc(1.99, 0, 3.5, (KEY_R, 0)).intersect(
        cq.Solid.makeBox(3.4, 5, 3.5, cq.Vector(KEY_R - 1.7, -2.5, 0))
    )
    return stem.fuse(head).clean()


def at_elbow_exit(shape):
    return shape.rotate((0, 0, 0), (0, 1, 0), 90).translate((ELBOW_MM, 0, ELBOW_MM))


def elbow():
    # Cross-drilled monolithic billet. Both bores meet at the bend and stay blind at the outside walls.
    arm = cq.Solid.makeBox(40, 40, ELBOW_MM + 20 - FACE_T, cq.Vector(-20, -20, FACE_T))
    leg = cq.Solid.makeBox(ELBOW_MM - FACE_T, 40, 40, cq.Vector(0, -20, ELBOW_MM - 20))
    blank = input_face().fuse(arm, leg, at_elbow_exit(output_face(0)))
    return (
        blank.cut(
            disc(THROAT_R, -1, ELBOW_MM + THROAT_R + 1),
            cq.Solid.makeCylinder(
                THROAT_R,
                ELBOW_MM + THROAT_R + PILOT_H + 1,
                cq.Vector(-THROAT_R, 0, ELBOW_MM),
                cq.Vector(1, 0, 0),
            ),
        )
        .cut(disc(PILOT_R + 0.04, -1, PILOT_H + 1.25))
        .clean()
    )


def joint():
    # Motor nose at Z150. The commercial housing mounts on the rear of its 12 mm rim.
    nose = JOINT_MM - FACE_T
    seat = nose - 33
    rear = bolt_circle(input_face(76), -1, FACE_T + 2, 68, 3.3, 4, 45)
    mount = ring(76, 54.04, seat - 10, 10)
    mount = bolt_circle(mount, seat - 11, 12, 59, 2.1, 6, 0)  # M5 tapped
    mount = bolt_circle(mount, seat - 11, 12, 68, 3.3, 4, 45)
    hub = output_face(JOINT_MM)
    # Register around the motor output without moving the seating plane.
    lip = ring(39, 35.035, nose - 1.5, 1.5)
    hub = bolt_circle(hub.fuse(lip), nose - 1, FACE_T + 2, 30, 2.75, 6, 90)
    hub = bolt_circle(hub, JOINT_MM - 5.5, 7, 30, 4.5, 6, 90)
    motor = ring(53, THROAT_R, nose - 115.5, 115.5 - 33)
    motor = motor.fuse(
        ring(64, THROAT_R, seat, 12),
        ring(52.5, THROAT_R, seat + 12, 15.5),
        ring(35, THROAT_R, nose - 5.5, 5.5),
    ).clean()
    motor = bolt_circle(motor, seat - 1, 14, 59, 2.8, 6, 0)
    motor = bolt_circle(motor, nose - 8, 9, 30, 2.1, 6, 90)
    parts = {
        "rear-plate": (rear, AL),
        "mount-ring": (mount, AL),
        "output-adapter": (hub.clean(), AL),
        "drive-envelope": (motor, 3.2 / (motor.Volume() * 1e-9)),
    }
    for i in range(4):
        angle = math.radians(45 + 90 * i)
        post = ring(6, 2.5, FACE_T, seat - 10 - FACE_T).translate(
            (68 * math.cos(angle), 68 * math.sin(angle), 0)
        )
        parts[f"post-{i + 1}"] = post, STEEL
    return parts


def location(matrix):
    tr = gp_Trsf()
    tr.SetValues(*matrix[:3].ravel().tolist())
    return cq.Location(tr)


def as_assembly(name, parts):
    assembly = cq.Assembly(name=name + "-module")
    for key, (shape, _) in parts.items():
        rgb = (
            (0.22, 0.30, 0.33)
            if key == "drive-envelope"
            else (0.75, 0.53, 0.22)
            if key == "output-adapter"
            else (0.64, 0.72, 0.75)
        )
        assembly.add(shape, name=key, color=cq.Color(*rgb))
    return assembly


def microscope_tool():
    # The existing cup's retainer captures the undercut on this nose.
    reference = cq.importers.importStep(str(ROOT / "reference/triAct-cup-drive.step")).val()
    nose = reference.rotate((0, 0, 0), (1, 0, 0), 180).translate((0, 0, 59.20))
    tool = input_face().fuse(disc(11.65, FACE_T, 30.001), nose).clean()
    if len(tool.Solids()) != 1 or not tool.isValid():
        raise ValueError("invalid TriAct cup tool")
    cq.exporters.export(tool, str(OUT / "microscope-cup-tool.step"))
    # Round-trip through STEP, then compare material against the original coupling.
    loaded = cq.importers.importStep(str(OUT / "microscope-cup-tool.step")).val()
    gauge = cq.Solid.makeBox(26, 26, 6, cq.Vector(-13, -13, 40))
    finished = loaded.intersect(gauge)
    mismatch = finished.cut(nose).Volume() + nose.cut(finished).Volume()
    if mismatch > 1e-5:
        raise ValueError(f"cup mating profile changed by {mismatch} cubic mm")
    return {
        "tool_mass_kg_7075": tool.Volume() * 2810e-9,
        "mating_profile_difference_mm3": mismatch,
        "terminal_face_to_tip_mm": 59.20 - 13.54,
    }


def export_layout(layout, parts, pose, destination, *, terminal=None):
    if layout.joint_mount:
        from joint_mount import produced_parts, moving_piece

        parts = {**parts, "joint": produced_parts()}
    frames, tip = layout.frames(pose)
    assembly = cq.Assembly(name=destination.stem)
    if layout.guided_camera_deg_per_m:
        from guided_elbow import installation, parts as guided_parts
        grips, jackets = installation()
        if layout.head:
            from camera_head_cad import new_parts
            head = new_parts()
            if layout.tool_model == "ace-cmount-split-yoke-A":
                from workcell.inspection_carrier.yoke.design import installed
                head, _, _ = installed(head)
            grips["tool"].update({name: shape for name, (shape, _) in head.items()})
        for name,frame in (("base",np.eye(4)),("tool",tip)):
            for key, shape in grips[name].items():
                assembly.add(shape, name=key, loc=location(frame))
        parts = {**parts, "elbow": {**guided_parts(), "elbow-key": (at_elbow_exit(clock_pin()), STEEL)}}
    if layout.rigid_tool:
        installed = tip @ transform(roll_z=90 * layout.rigid_tool.clock_quarters)
        if terminal is None:
            terminal = cq.Assembly(name="Tool-collision-envelopes")
            for index, box in enumerate(layout.rigid_tool.boxes):
                low, high = np.asarray(box).reshape(2,3)
                shape = cq.Solid.makeBox(*(high-low),cq.Vector(*low))
                terminal.add(shape,name=f"Envelope-{index}")
        assembly.add(terminal, name="Rigid-tool", loc=location(installed))
    angles = iter(enumerate(pose,1))
    for i, ((module, _), frame) in enumerate(zip(layout.modules, frames)):
        pieces = parts[module]
        if layout.guided_camera_deg_per_m:
            pieces = {**pieces, "camera-jacket": (jackets[module], 0)}
        if module == "joint":
            axis, angle = next(angles)
            rotating = (
                {n for n in pieces if moving_piece(n)}
                if layout.joint_mount else {"output-adapter", "joint-key"}
            )
            if axis == 5 and layout.retainer:
                from workcell.inspection_carrier.retainer.package_cad import make
                cartridge, _, _, _, _, output = make()
                pieces = {**pieces, **cartridge}
                rotating.update(output)
            pieces = {
                key: (
                    shape.rotate((0, 0, 0), (0, 0, 1), angle)
                    if key in rotating
                    else shape,
                    density,
                )
                for key, (shape, density) in pieces.items()
            }
        assembly.add(as_assembly(module, pieces), loc=location(frame), name=f"{i + 1}-{module}")
    assembly.export(str(destination))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", type=Path, help="build a custom assembly from an ordered layout")
    parser.add_argument("--step", type=Path, help="destination STEP for the custom assembly")
    parser.add_argument("--degrees", type=float, nargs="+", help="joint coordinates, in base-to-tool order")
    args = parser.parse_args()
    if bool(args.layout) != bool(args.step) or (args.degrees and not args.layout):
        parser.error("use --layout and --step together; --degrees selects a pose for that layout")
    OUT.mkdir(exist_ok=True)
    parts = {"joint": joint(), "link": {"link": (link(), AL)}, "elbow": {"elbow": (elbow(), AL)}}
    for module, pieces in parts.items():
        pieces[module + "-key"] = clock_pin().moved(location(EXITS[module])), STEEL
    if args.layout:
        layout = Layout.read(args.layout)
        export_layout(layout, parts, args.degrees or [0.0] * layout.axes, args.step)
        return
    (OUT / "microscope-tool.json").write_text(json.dumps(microscope_tool(), indent=2) + "\n")
    stats = {}
    for module, pieces in parts.items():
        as_assembly(module, pieces).export(str(OUT / f"{module}.step"))
        for name, (shape, density) in pieces.items():
            if not shape.isValid() or len(shape.Solids()) != 1:
                raise ValueError(f"invalid solid {name}")
            mass = shape.Volume() * 1e-9 * density
            stats[name] = {
                "mass_kg": mass,
                "center_m": (np.array(shape.Center().toTuple()) * 0.001).tolist(),
                "inertia_kgm2": (np.array(cq.Shape.matrixOfInertia(shape)) * density * 1e-15).tolist(),
            }
            cq.exporters.export(shape, str(OUT / f"{name}.stl"), tolerance=0.08, angularTolerance=0.15)
    (OUT / "inertias.json").write_text(json.dumps(stats, indent=2) + "\n")
    for path in sorted((ROOT / "layouts").glob("*.json")):
        layout = Layout.read(path)
        export_layout(layout, parts, [0.0] * layout.axes, OUT / f"assembly-{path.stem}.step")


if __name__ == "__main__":
    main()
