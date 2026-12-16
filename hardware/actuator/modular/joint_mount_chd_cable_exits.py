"""Sweep the proposed power cable exit bends against the reopened native CHD joint."""

import json
import math

import cadquery as cq

from joint_mount_chd_cable_spans import BASE, DEFAULT_RADIUS, JACKET_MM, OUT
from joint_mount_chd_terminal_bus import digest


def jacket_bend(x, sign, radius):
    """Local +Y exit viewed outward from the grip, on either side."""
    z = 75 if sign == 1 else 57

    def point(angle):
        return cq.Vector(
            x, 64 + radius * (1 - math.cos(angle)), z + sign * radius * math.sin(angle)
        )

    arc = cq.Edge.makeThreePointArc(point(0), point(math.pi / 4), point(math.pi / 2))
    profile = cq.Wire.makeCircle(JACKET_MM / 2, point(0), cq.Vector(0, 0, sign))
    return cq.Solid.sweep(profile, [], arc)


def run():
    OUT.mkdir(exist_ok=True)
    joint_path = BASE / "chd-20/joint.step"
    joint = cq.importers.importStep(str(joint_path)).val()
    assembly = cq.Assembly(name="CHD-local-quarter-bend-study")
    assembly.add(joint, name="reopened-joint", color=cq.Color(0.52, 0.55, 0.58))
    # clamp.step includes short illustrative jackets. Rebuild only the attachment hardware.
    from joint_mount_chd_power_clamp import build

    for name, (solid, _) in build().items():
        assembly.add(solid, name=name, color=cq.Color(0.20, 0.25, 0.28))
    rows = []
    bends = {}
    for sign, label in [(1, "front"), (-1, "rear")]:
        for lane, x in enumerate((-15, -5, 5, 15), 1):
            bend = jacket_bend(x, sign, DEFAULT_RADIUS)
            assert bend.isValid()
            expected = math.pi * (JACKET_MM / 2) ** 2 * DEFAULT_RADIUS * math.pi / 2
            assert math.isclose(bend.Volume(), expected, rel_tol=1e-7)
            name = f"{label}-lane-{lane}"
            assembly.add(bend, name=name, color=cq.Color(0.9, 0.35, 0.075))
            bends[name] = bend
            gap = bend.distance(joint)
            rows.append(
                dict(bend=name, native_joint_clearance_mm=gap, volume_mm3=bend.Volume())
            )
    path = OUT / "joint-exit-bends.step"
    assembly.save(str(path))
    reopened = cq.importers.importStep(str(path)).val()
    pair_gap = min(
        b.distance(other)
        for i, b in enumerate(bends.values())
        for other in list(bends.values())[i + 1 :]
    )
    assert (
        abs(pair_gap - (10 - JACKET_MM)) < 1e-5
        and min(r["native_joint_clearance_mm"] for r in rows) > 0
    )
    # A straight, axially extended centerline crosses the front stator carrier.
    straight = cq.Solid.makeCylinder(JACKET_MM / 2, 90, cq.Vector(5, 64, 75))
    carrier = cq.importers.importStep(str(BASE / "chd-20/stator-carrier.step")).val()
    hit = straight.intersect(carrier).Volume()
    assert hit > 0
    (OUT / "local-cad.json").write_text(
        json.dumps(
            dict(
                source_joint_sha256=digest(joint_path),
                export_sha256=digest(path),
                reopened_solid_count=len(reopened.Solids()),
                bends=rows,
                nearest_jacket_to_jacket_mm=pair_gap,
                straight_front_control_interference_mm3=hit,
                checks="Cable-to-native-joint and mutual bend clearance at clock zero. Grip contact, strain relief, rotating neighbours and free-loop clearance require separate checks.",
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
