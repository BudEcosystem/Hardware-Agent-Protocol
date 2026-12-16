"""Tolerance and tool-access checks at the TA90-A camera head."""

import json
import math

import cadquery as cq

from cad import disc
from camera_head_cad import DEST, FEET, MOUNTS, PORT, REAR, box, lateral, new_parts
from check_fit import overlap
from guided_elbow import installation


def assembly_keepout(plug, max_drop):
    # Sweep the nominal socket across the whole ±0.25 mm XY square. Expand its
    # radius and tip by 0.5 mm; the square axial edge conservatively bounds a round tip.
    x, y = 7.9, -6.2
    radius, side, depth = 7.0, 0.5, 6.8
    profile = cq.Workplane("XY", origin=(x, y, REAR - depth)).rect(side, side).wires()
    solid = profile.offset2D(radius, kind="arc").extrude(depth).val()
    path = DEST / "unused-io-keepout.step"
    cq.exporters.export(solid, str(path))
    reread = cq.importers.importStep(str(path)).val()
    expected = depth * (side**2 + 4 * side * radius + math.pi * radius**2)
    assert len(reread.Solids()) == 1 and reread.isValid()
    assert abs(reread.Volume() - expected) < 1e-5
    fits = []
    for drop in (5.9, max_drop, 6.0, 6.5):
        sample = box(
            PORT[0] - 7, PORT[1] - drop, REAR - 49, PORT[0] + 7, PORT[1] + 13.5, REAR
        )
        vol = overlap(reread, sample)
        assert (vol > 1e-5) == (drop > max_drop)
        fits.append(dict(extent_toward_io_mm=drop, interference_mm3=vol))
    assert abs(overlap(plug, reread) - fits[-1]["interference_mm3"]) < 1e-6
    # Hirose's 11 mm flange and 10 mm hex (across flats), in any clock position.
    # This is component-only; a camera washer, boss or cap may govern.
    barrel_radius = max(11 / 2, 10 / math.sqrt(3))
    worst_plug = plug.translate((0.25, -0.25, 0))
    center_distance = math.hypot(x - PORT[0] - 7 - 0.25, PORT[1] - y - 6.5 - 0.25)
    barrel = disc(barrel_radius, REAR - 6.3, 6.3, (x, y))
    gap = worst_plug.distance(barrel)
    assert abs(gap - (center_distance - barrel_radius)) < 1e-6
    return dict(
        assembly_frame_step=path.name,
        keepout_depth_mm=depth,
        checked_volume_mm3=reread.Volume(),
        boundary_profiles=fits,
        conditional_catalog_receptacle_radius_mm=barrel_radius,
        conditional_component_gap_mm=gap,
        max_installed_receptacle_od_for_half_mm_clearance_mm=2
        * (center_distance - 0.5),
    )


def main():
    parts = new_parts()
    grip = installation()[0]["tool"]
    all_shapes = {**grip, **{name: v[0] for name, v in parts.items()}}
    # Tool shanks from the open side to the screw heads. Screw being driven is excluded.
    # The foot can be fully tightened before fitting the camera.
    access = {}
    for i, (x, y) in enumerate(FEET, 1):
        name = f"foot-screw-{i}"
        driver = disc(3, 20, 90, (x, y))
        access[name] = max(
            overlap(driver, s) for k, s in all_shapes.items() if k != name
        )
    for i, (x, z) in enumerate(MOUNTS, 1):
        name = f"camera-screw-{i}"
        driver = lateral(2.5, -110, 87, x, z)
        access[name] = max(
            overlap(driver, s) for k, s in all_shapes.items() if k != name
        )
    assert max(access.values()) < 1e-5
    plug = parts["field-plug-envelope"][0]
    socket = disc(6.5, REAR - 6.3, 6.3, (7.9, -6.2))
    trials = []
    for allowance in (0, 0.1, 0.25, 0.5):
        dx = 7.9 - PORT[0] - 7 - allowance
        dy = PORT[1] - (-6.2) - 6.5 - allowance
        moved = plug.translate((allowance, -allowance, 0))
        gap = math.hypot(dx, dy) - 6.5
        vol = overlap(socket, moved)
        assert (vol > 1e-5) == (gap < 0)
        assert abs(socket.distance(moved) - max(gap, 0)) < 1e-6
        trials.append(
            dict(xy_error_each_mm=allowance, signed_gap_mm=gap, overlap_mm3=vol)
        )
    # Compute the mating requirement for a 0.5 mm residual gap with ±0.25 mm relative XY.
    max_drop = (
        PORT[1]
        + 6.2
        - 0.25
        - math.sqrt((6.5 + 0.5) ** 2 - (7.9 - PORT[0] - 7 - 0.25) ** 2)
    )
    report = dict(
        attached_centers_mm={
            k: list(parts[k][0].Center().toTuple())
            for k in ("camera-envelope", "field-plug-envelope", "tail")
        },
        screwdriver_overlap_mm3=access,
        connector_corner_trials=trials,
        assumed_spare_io_keepout_diameter_mm=13,
        plug_max_halfwidth_mm=7,
        max_plug_extent_toward_io_for_half_mm_clearance_mm=max_drop,
        inspection=assembly_keepout(plug, max_drop),
    )
    (DEST / "access-and-tolerance.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
