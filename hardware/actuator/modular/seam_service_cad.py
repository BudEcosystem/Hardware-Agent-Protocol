"""Check continuous screw and short-driver access against exported TA90-A modules at home."""

import argparse
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import disc, location
from check_fit import overlap
from kit import BOLT_R, Layout
from seam_inventory import JOINT_HARDWARE_ENVELOPES, SERVICE_PROFILE, write_inventory, component_step


def direction(angle):
    return np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])


def capsule(radius, length, z, height):
    """Exact linear sweep of a vertical cylinder along X."""
    return (
        cq.Workplane("XY")
        .workplane(offset=z)
        .moveTo(0, -radius)
        .lineTo(length, -radius)
        .threePointArc((length + radius, 0), (length, radius))
        .lineTo(0, radius)
        .threePointArc((-radius, 0), (0, -radius))
        .close()
        .extrude(height)
        .val()
    )


def placed(shape, angle, xy):
    return shape.rotate((0, 0, 0), (0, 0, 1), angle).translate((*xy, 0))


@lru_cache
def side_sweep():
    # Screw tip 0.5 mm above the input land. Washer travels on the shank against the collar.
    return cq.Compound.makeCompound(
        [
            capsule(r, 110, z, h)
            for r, z, h in ((3, 10.5, 20), (6, 28.9, 1.6), (6.8, 30.5, 3.3))
        ]
    )


@lru_cache
def tool_sweep():
    # The triangle with its far edge tangent to the end arc encloses every handle
    # centerline through +/-30 degrees. A 2.5 mm offset includes the handle radius.
    length = 65
    half = length * math.tan(math.radians(30))
    edge = (
        cq.Workplane("XY")
        .moveTo(0, 0)
        .lineTo(length, -half)
        .lineTo(length, half)
        .close()
        .wire()
        .val()
        .offset2D(2.5)[0]
    )
    sector = cq.Solid.extrudeLinear(edge, [], cq.Vector(0, 0, 16.4)).translate(
        (0, 0, 17.4)
    )
    assert sector.isValid()
    # Include the driver stem at every screw depth. Clearance to the module only.
    return cq.Compound.makeCompound(
        [sector, disc(2.5, 12.8, 21), capsule(2.5, 175, 15.8, 18.0)]
    )


@lru_cache
def insert_sweep():
    # Full shank above mating plane; minor-diameter gauge in the intentional tapped contact.
    return cq.Compound.makeCompound(
        [
            disc(2.45, -8.4, 8.4),
            disc(3, 0, 30.5),
            disc(6, 10, 20.5),
            disc(6.8, 11.6, 22.2),
        ]
    )


@lru_cache
def seated():
    shank = disc(3, -8.4, 20)
    hex_socket = (
        cq.Workplane("XY")
        .workplane(offset=14.9 - 2.08)
        .polygon(6, 4 / math.cos(math.pi / 6))
        .extrude(3)
        .val()
    )
    collar = disc(6.8, 11.6, 3.3).cut(hex_socket)
    washer = disc(6, 10, 1.6).cut(disc(3.2, 9, 4))
    return cq.Compound.makeCompound([shank.fuse(collar), washer])


def joint_head_envelopes():
    """External hardware on the modeled plates. The unthreaded cylinders bound heads and washers."""
    pieces = []
    for count, phase, pcd, z, r, h in JOINT_HARDWARE_ENVELOPES:
        for i in range(count):
            pieces.append(disc(r, z, h, pcd / 2 * direction(phase + 360 * i / count)))
    return cq.Compound.makeCompound(pieces)


def bbox(s):
    b = s.BoundingBox()
    return np.array([[b.xmin, b.ymin, b.zmin], [b.xmax, b.ymax, b.zmax]])


def nearby(box, other, clearance):
    return np.all(box[1] + clearance >= other[0]) and np.all(
        other[1] + clearance >= box[0]
    )


def clear(shape, obstacles, *, seat=False):
    box = bbox(shape)
    for name, solid, bounds in obstacles:
        if not nearby(box, bounds, 0.2):
            continue
        if seat:
            if overlap(shape, solid) > 1e-4:
                return False
        elif shape.distance(solid) < 0.2:
            return False
    return True


def obstacle(name, shape):
    return name, shape, bbox(shape)


def angles(radial):
    # Check the straight outward route first, followed by symmetric side approaches.
    return [
        radial + sign * delta
        for delta in range(0, 181, 15)
        for sign in ((1,) if delta in (0, 180) else (1, -1))
    ]


def route(sweep, xy, radial, frame, obstacles):
    for angle in angles(radial):
        tested = placed(sweep, angle, xy).moved(frame)
        if clear(tested, obstacles):
            return angle % 360
    return None


def inspect(layout, parts, step=None, fixtures=()):
    if layout.guided_camera_deg_per_m or layout.retainer_model or layout.motor_harness:
        raise ValueError("installation accessories require their own obstacle solids")
    frames, _ = layout.frames([0] * layout.axes)
    history, rows = [obstacle(name, solid) for name, solid in fixtures], []
    assembly = cq.Assembly(name="TA90-service-study") if step else None
    if assembly:
        for name, solid in fixtures:
            assembly.add(solid, name=name)
    for i, ((kind, clock), matrix) in enumerate(
        zip(layout.modules, frames, strict=True)
    ):
        loc = location(matrix)
        body = parts[kind].moved(loc)
        history.append(obstacle(f"{i + 1}-{kind}", body))
        if assembly:
            assembly.add(body, name=f"Module-{i + 1}-{kind}")
        if not i:
            continue
        stations = []
        for k in range(4):
            angle = 45 + 90 * k
            xy = BOLT_R * direction(angle)
            screw = seated().translate((*xy, 0)).moved(loc)
            stations.append(obstacle(f"Seam-{i}-screw-{k + 1}", screw))
        for k, (screw_name, screw, _) in enumerate(stations):
            radial = 45 + 90 * k
            xy = BOLT_R * direction(radial)
            # All other screws at this seam can already be seated.
            scene = history + stations[:k] + stations[k + 1 :]
            axial = insert_sweep().translate((*xy, 0)).moved(loc)
            insert_ok = clear(axial, scene, seat=True)
            approach = route(side_sweep(), xy, radial, loc, scene)
            driver = route(tool_sweep(), xy, radial, loc, scene)
            rows.append(
                dict(
                    seam=i,
                    receiver=i + 1,
                    kind=kind,
                    quarter_turn=clock,
                    station=k + 1,
                    axis_origin_mm=(matrix @ [*xy, 0, 1])[:3].round(5).tolist(),
                    axial_pass=insert_ok,
                    entry_deg=approach,
                    driver_bisector_deg=driver,
                )
            )
            if assembly:
                assembly.add(screw, name=screw_name, color=cq.Color(0.35, 0.49, 0.67))
        history.extend(stations)
    if assembly:
        assembly.export(str(step))
        reopened = cq.importers.importStep(str(step)).val()
        expected = sum(len(p.Solids()) for _, p, _ in history)
        assert len(reopened.Solids()) == expected
    return dict(
        service_profile=SERVICE_PROFILE,
        assembly=layout.identity,
        modules=layout.modules,
        zero_pose_deg=[0] * layout.axes,
        stations=rows,
        passed=all(
            r["axial_pass"]
            and r["entry_deg"] is not None
            and r["driver_bisector_deg"] is not None
            for r in rows
        ),
    )


def load_parts(layout=None):
    parts = {
        k: cq.importers.importStep(str(component_step(k,layout))).val()
        for k in ("joint", "link", "elbow")
    }
    if layout is None or not layout.joint_mount:
        parts["joint"] = cq.Compound.makeCompound([parts["joint"], joint_head_envelopes()])
    return parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--step", type=Path)
    parser.add_argument(
        "--obstacle",
        type=Path,
        action="append",
        default=[],
        help="stationary world-coordinate STEP in mm; repeat for multiple obstacles",
    )
    a = parser.parse_args()
    layout = Layout.read(a.layout)
    parts = load_parts(layout)
    fixtures = [
        (f"Fixture-{i + 1}", cq.importers.importStep(str(path)).val())
        for i, path in enumerate(a.obstacle)
    ]
    report = inspect(layout, parts, a.step, fixtures)
    report["fixture_sha256"] = [
        hashlib.sha256(path.read_bytes()).hexdigest() for path in a.obstacle
    ]
    write_inventory(layout, a.report.with_suffix(".bom.csv"))
    report["step_inputs"] = {
        k: hashlib.sha256(component_step(k,layout).read_bytes()).hexdigest() for k in parts
    }
    a.report.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"{len(report['stations'])} fasteners, complete service path={report['passed']}",
        flush=True,
    )


if __name__ == "__main__":
    main()
