"""Machine and check the balanced force-gauge plate that reuses the microscope drive socket."""

import csv
from hashlib import sha256
import json
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import location
from joint_mount import centers, screw

ROOT = Path(__file__).resolve().parent
POST = ROOT / "generated/post-mount"
PICKUP = POST / "chd-25/pickup"
DEST = POST / "chd-25/output-retention/dial-torque-fixture"
RADIUS = 70.0
THICK = 10.0
EAR = 8.0


def cylinder(r, z, h, x=0, y=0):
    return cq.Solid.makeCylinder(r, h, cq.Vector(x, y, z))


def build():
    DEST.mkdir(parents=True, exist_ok=True)
    # Native socket mating face at z=0; positive z points towards the station.
    bolt_xy = list(centers(4, 40, 45))
    plate = cylinder(47, -THICK, THICK).fuse(
        cq.Solid.makeBox(2 * RADIUS, 2 * EAR, THICK, cq.Vector(-RADIUS, -EAR, -THICK))
    )
    for x in (-RADIUS, RADIUS):
        plate = plate.fuse(cylinder(EAR, -THICK, THICK, x))
        plate = plate.cut(cylinder(2.1, -THICK, THICK, x))
    for x, y, _ in bolt_xy:
        plate = plate.cut(cylinder(2.5, -THICK, THICK, x, y))
    plate = plate.clean()
    assert (
        len(plate.Solids()) == 1
        and np.linalg.norm(plate.Center().toTuple() - np.array([0, 0, -THICK / 2]))
        < 1e-7
    )
    step = DEST / "balanced-gauge-plate.step"
    cq.exporters.export(plate, str(step))
    solid = cq.importers.importStep(str(step)).val()
    assert solid.isValid() and abs(solid.Volume() - plate.Volume()) < 1e-5
    section = cq.Workplane(obj=solid).section(-THICK / 2).translate((0, 0, THICK / 2))
    cq.exporters.export(section, str(DEST / "plate-profile.dxf"))
    socket_path = ROOT / "workcell/direct_access/mechanical/pickup.step"
    socket = cq.importers.importStep(str(socket_path)).val()
    fasteners = [screw(6, 12, 3.5, 3.5).translate(xy) for xy in bolt_xy]
    parts = [solid, socket, *fasteners]
    names = [
        "balanced gauge plate",
        "drive socket",
        *(f"M6 x 12 screw {i+1}" for i in range(4)),
    ]
    assembly = cq.Assembly(name="Dial torque instrument")
    for name, shape in zip(names, parts, strict=True):
        assembly.add(shape, name=name)
    overlaps = [a.intersect(b).Volume() for i, a in enumerate(parts) for b in parts[:i]]
    assert max(overlaps) < 1e-6 and solid.distance(socket) < 1e-7
    assembly.export(str(DEST / "manual-torque-tool.step"))
    assert (
        sum(
            len(s.Solids())
            for s, _, _, _ in cq.Assembly.load(str(DEST / "manual-torque-tool.step"))
        )
        == 6
    )
    assert all(abs(s.BoundingBox().zmin + 8.5) < 1e-6 for s in fasteners)
    rackfile = PICKUP / "four-knob-mission/indexed-overhead-stations.step"
    rack = [
        (name.split("/")[-1], s.moved(loc))
        for s, name, loc, _ in cq.Assembly.load(str(rackfile))
    ]
    assert len(rack) == 52
    frames = json.loads((PICKUP / "guided-approach.json").read_bytes())[
        "world_from_station_cad_mm"
    ]
    # The cylinder encloses any plate clock angle and all translations through the 25 mm withdrawal.
    envelope = cylinder(RADIUS + EAR, -THICK - 25, THICK + 25)

    def placed(s, world):
        return (
            s.rotate((0, 0, 0), (0, 1, 0), 90)
            .translate((-60, 0, 236))
            .moved(location(np.array(world)))
        )

    gaps = {}
    for station, world in frames.items():
        swept = placed(envelope, world)
        gap, neighbor = min((swept.distance(s), name) for name, s in rack)
        assert gap > 0.1, (station, neighbor, gap)
        gaps[station] = dict(swept_gap_mm=gap, nearest_solid=neighbor)
    report = dict(
        lever_radius_mm=RADIUS,
        plate_thickness_mm=THICK,
        axial_thread_engagement_nominal_mm=8.5,
        plate_mass_kg_at_2700kg_m3=solid.Volume() * 2.70e-6,
        plate_center_mm=solid.Center().toTuple(),
        thread_model="5 mm tap-drill geometry. Cut M6 x 1 through and deburr.",
        rack_parts=len(rack),
        assembly_parts=6,
        maximum_nominal_intersection_mm3=max(overlaps),
        plate_all_clock_25mm_withdrawal=gaps,
        fixture_STEP_sha256=sha256(step.read_bytes()).hexdigest(),
        rack_STEP_sha256=sha256(rackfile.read_bytes()).hexdigest(),
        reused_socket_sha256=sha256(socket_path.read_bytes()).hexdigest(),
    )
    (DEST / "cad-check.json").write_text(json.dumps(report, indent=2) + "\n")
    with (DEST / "fixture-bom.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "qty", "description"])
        w.writerows(
            [
                [
                    "Balanced gauge plate",
                    1,
                    "Machine 6061-T6 plate to drawing. Thread the four mounting holes.",
                ],
                [
                    "Microscope drive socket",
                    1,
                    "Reuse the fitted 7075-T6 double-D pickup; included in manual-torque-tool.step.",
                ],
                [
                    "M6 x 12 socket-head screws",
                    4,
                    "Reuse the four fasteners supplied with the pickup.",
                ],
                [
                    "Gauge pin and clevis",
                    2,
                    "Select a double-shear clevis fitting the 10 mm ear with a retained 4 mm nominal pin; survey clearance in the actual setup.",
                ],
                [
                    "Calibrated force gauge",
                    2,
                    "One per ear. Record range, uncertainty, zero and force trace. Choose range from the allowed station load.",
                ],
            ]
        )
    from chd25_dial_fixture_drawing import draw

    draw(DEST, parts)
    print(json.dumps(gaps))


if __name__ == "__main__":
    build()
