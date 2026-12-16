"""Check vertical gate stroke, each shelf's register and the cassette service motion."""

from pathlib import Path
import argparse
import json
import sys
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from index_check import entities, tree, box_intersects, check_sweep, Z0, Z1
from travel import SCENE, sha

BODY = "Cassette | printable shell"
COMB = "Cassette | printable comb"


def closed_cube(name, lo, hi):
    v = np.array(
        [[x, y, z] for z in [lo[2], hi[2]] for y in [lo[1], hi[1]] for x in [lo[0], hi[0]]]
    )
    f = np.array(
        [
            (0, 2, 3),
            (0, 3, 1),
            (4, 5, 7),
            (4, 7, 6),
            (0, 1, 5),
            (0, 5, 4),
            (2, 6, 7),
            (2, 7, 3),
            (0, 4, 6),
            (0, 6, 2),
            (1, 3, 7),
            (1, 7, 5),
        ]
    )
    return dict(name=name, v=v, f=f, lo=v.min(0), hi=v.max(0), tree=None)


def probe(parts, start, direction, limit=100):
    hits = [tree(p).ray_cast(Vector(start), Vector(direction), limit) for p in parts]
    return min([h[3] for h in hits if h[2] is not None], default=None)


def shelf_datums(rack, gate, registered):
    housing = (
        [p for p in rack if p["name"] == BODY]
        if registered
        else [p for p in rack if p["name"].startswith(("Slot ", "Cassette • ")) and not p["gate"]]
    )
    result = []
    for i in range(1, 7):
        z = 156 + (i - 4) * 7.5
        # Probe both real seats and lips near the long edges of actual glass.
        down = [probe(housing, [-80, -144 + sign * 11.8, z], [0, 0, -1], 3) for sign in (-1, 1)]
        up = [probe(housing, [-80, -144 + sign * 11.8, z], [0, 0, 1], 3) for sign in (-1, 1)]
        sides = [probe(housing, [-80, -144, z], [0, sign, 0], 25) for sign in (-1, 1)]
        distal = probe(housing, [-80, -144, z], [1, 0, 0], 45)
        front = probe(gate, [-80, -133, z], [-1, 0, 0], 45)
        off = probe(gate, [-80, -133, z - 3.75], [-1, 0, 0], 45)
        assert all(x is not None for x in [*down, *up, *sides, distal, front])
        assert np.allclose(down, 0.5, atol=0.005) and np.allclose(up, 1.15, atol=0.005)
        assert np.allclose(sides, 13, atol=0.005) and abs(distal - 37.90) < 0.005
        assert abs(front - 37.72) < 0.005 and off is None
        # Reference glass itself - broad faces, not bounding-box annotation.
        g = next(
            p for p in rack if p["name"] == ("Glass slide" if i == 4 else f"Stored slide {i:02d}")
        )
        assert np.allclose(g["hi"] - g["lo"], [75, 25, 1], atol=0.002)
        assert np.allclose((g["lo"] + g["hi"]) / 2, [-80, -144, z], atol=0.002)
        result.append(
            dict(
                slot=i,
                shelf_z_mm=z,
                actual_glass_center_mm=((g["hi"] + g["lo"]) / 2).round(3).tolist(),
                seat_gap_mm=[round(x - 0.5, 3) for x in down],
                upper_gap_mm=[round(x - 0.5, 3) for x in up],
                side_gap_mm=[round(x - 12.5, 3) for x in sides],
                distal_gap_mm=round(distal - 37.5, 3),
                closed_label_end_gap_mm=round(front - 37.5, 3),
                open_label_end_ray_clear=True,
            )
        )
    return result


def run():
    scene = bpy.data.scenes[SCENE]
    bpy.context.window.scene = scene
    items = entities(scene)
    rack = [p for p in items if p["moving"]]
    gate = [p for p in rack if p["gate"]]

    registered = any(p["name"] == BODY for p in rack)
    hits = []
    narrow = 0
    spring = "Comb • return spring"
    for p in gate:
        for q in items:
            if q["gate"] or q["name"] == spring:
                continue
            zlo, zhi = (0, 3.75) if q["moving"] else (Z0, Z1 + 3.75)
            if not box_intersects(p, q, zlo, zhi):
                continue
            narrow += 1
            reason = check_sweep(p, q, zlo, zhi)
            if reason:
                hits.append(dict(moving=p["name"], other=q["name"], reason=reason))
    # Spring centreline compressed length from the actual saved driver. A small end turn
    # enters each seat; the model is not a spring force or fixed-end stress calculation.
    ranges = []
    spring_object = bpy.data.objects[spring]
    for frame in (164, 145):
        scene.frame_set(frame)
        ev = spring_object.evaluated_get(bpy.context.evaluated_depsgraph_get())
        coords = [p.co.z * ev.scale.z + ev.location.z for p in ev.data.splines[0].points]
        ranges.append([round(min(coords), 4), round(max(coords), 4)])
    assert ranges == [[152.75, 162.0], [156.5, 162.0]]
    c = closed_cube("travel", [-1, -1, 0], [1, 1, 1])
    obstacle = closed_cube("intermediate", [-0.1, -0.1, 2], [0.1, 0.1, 2.2])
    displaced = closed_cube("beside", [1.1, -0.1, 2], [1.3, 0.1, 2.2])
    assert check_sweep(c, obstacle, 0, 3.75) and not check_sweep(c, displaced, 0, 3.75)
    service = {}
    register = {}
    if registered:
        body = next(p for p in rack if p["name"] == BODY)
        plate = next(p for p in rack if p["name"] == "Lift • receiver carriage")
        # Rays start inside each finished aperture. Measure both directions on
        # the saved shell, as well as each actual cylindrical register dowel.
        pin_radii = []
        hole_extents = []
        for i, (x, y) in enumerate(((-22, -15.7), (24, 15.2)), 1):
            center = np.array([x - 80, y - 144, 130.90])
            pin = next(p for p in rack if p["name"] == f"Register | 3 mm dowel {i}")
            rr = [
                probe([pin], center, d, 4) for d in ([1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0])
            ]
            hh = [
                probe([body], center, d, 4) for d in ([1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0])
            ]
            assert np.allclose(rr, [1.50] * 4, atol=0.003)
            assert np.allclose(hh, [1.63 + (i - 1) * 0.40] * 2 + [1.63] * 2, atol=0.003)
            pin_radii.append([round(x, 3) for x in rr])
            hole_extents.append([round(x, 3) for x in hh])
        # Positive flush seating on the Z130 register, clear tool access throughout
        # the bolt length as each screw backs out in the parked neutral pose.
        assert abs(plate["hi"][2] - 130) < 0.001 and abs(body["lo"][2] - 130) < 0.001
        corridors = []
        for i, (x, y) in enumerate(((-31, -16.1), (-31, 15.2)), 1):
            cen = np.array([x - 80, y - 144, 0])
            head = next(p for p in rack if p["name"] == f"Register | M2x6 screw {i}")
            assert abs(head["hi"][2] - 131.771) < 0.001
            # A square enclosing the full AF1.3 driver shank (circumdiameter 1.50).
            tool = closed_cube("driver", cen + [-0.80, -0.80, 131.82], cen + [0.80, 0.80, 184])
            for q in items:
                if not box_intersects(tool, q, 0, 0):
                    continue
                if tree(tool).overlap(tree(q)):
                    raise ValueError("Driver access: " + q["name"])
            corridors.append(round(184 - 131.82, 3))
        register = dict(
            floor_seat_z_mm=130.0,
            receiver_top_z_mm=round(float(plate["hi"][2]), 4),
            pin_radii_four_directions_mm=pin_radii,
            hole_extents_four_directions_mm=hole_extents,
            hole_axis_order=["+X", "-X", "+Y", "-Y"],
            driver_square_mm=1.6,
            parked_driver_corridor_height_mm=corridors,
            head_recess_below_floor_mm=0.029,
        )
        # Remove two clamp screws, retain receiver pins and carriage; move only
        # the complete cassette/load/actuator in Z from its neutral keyed index.
        removed = [p for p in rack if p["name"].startswith("Register | M2x6 screw")]
        shell = [p for p in rack if not p["name"].startswith(("Lift • ", "Register | "))]
        stays = [p for p in items if all(p is not s for s in shell + removed)]
        service_hits = []
        for p in shell:
            for q in stays:
                # Flat floor initially seats on receiver; their plane contact is intended.
                # Raise it 0.001 mm before BVH occupancy; report starting seats separately.
                if not box_intersects(p, q, 0.001, 12):
                    continue
                h = check_sweep(p, q, 0.001, 12)
                if h:
                    service_hits.append([p["name"], q["name"], h])
        assert len(removed) == 2
        service = {
            "released_screws": [p["name"] for p in removed],
            "lift_proved_mm": 12,
            "carried_components": len(shell),
            "fixed_components": len(stays),
            "intrusions": service_hits,
        }
    return dict(
        source_sha256=sha(bpy.data.filepath),
        gate_stroke_mm=3.75,
        combined_gate_index_range_against_fixed_mm=[Z0, Z1 + 3.75],
        gate_components=len(gate),
        narrow_pairs=narrow,
        intrusions=hits,
        spring_centerline_z_mm=ranges,
        spring_end_condition="seated turns; force not simulated",
        intermediate_obstacle_positive_control=True,
        side_negative_control=True,
        shelves=shelf_datums(rack, gate, registered),
        register=register,
        service=service,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    j = run()
    opt.out.write_text(json.dumps(j, indent=2) + "\n")
    print("GATE", j["intrusions"], j["service"].get("intrusions"), flush=True)
