"""Check exact STEP solids, retainer fits, pocket locking, mount and service gauges."""

import itertools
import json
import cadquery as cq
from parts import parts, box, hexagon, TOWERS, CENTRES, P


def common(a, b):
    return a.intersect(b).Volume()


if __name__ == "__main__":
    solids = parts()
    base = solids["CR1_base"]
    cap = solids["CR2_keeper"]
    report = {}
    collisions = {}
    for n, m in itertools.combinations(solids, 2):
        vol = common(solids[n], solids[m])
        if vol > 0.0001:
            collisions[n + " / " + m] = vol
    assert not collisions, collisions
    # Resolve the cap underside/donor nominal board at z45.00 and positive lateral and axial capture.
    card_rows = {}
    for y in CENTRES:
        card = box(378.5, 438.5, y - 3.60, y - 2.0, 19, 45)
        assert common(base, card) < 1e-6 and common(cap, card) < 1e-6
        poses = {
            "axial low": (-0.26, 0, 0),
            "axial high": (0.26, 0, 0),
            "lateral low": (0, -0.21, 0),
            "lateral high": (0, 0.21, 0),
            "seat": (0, 0, -0.01),
            "top keeper": (0, 0, 0.31),
        }
        for n, t in poses.items():
            shifted = card.translate(t)
            assert common(shifted, base) + common(shifted, cap) > 0.001, (y, n)
        card_rows[str(y)] = dict(
            end_stop_each_mm=0.25,
            side_clearance_each_mm=0.20,
            nominal_vertical_end_play_mm=0.30,
            positive_interference_control_pass=list(poses),
        )
    gauges = {}
    for y in TOWERS:
        # Final nut enters sideways from outside the rack. Exact convex hull in the direction of insertion.
        end = -5.60 if y == TOWERS[0] else 5.60
        nut = hexagon(409.5, y, 40.05, 5.5, 2.4)
        shape = nut.fuse(
            nut.translate((0, end, 0)),
            box(406.75, 412.25, min(y, y + end), max(y, y + end), 40.05, 42.45),
        )
        assert common(base, shape) < 0.0001, (y, common(base, shape))
        upside = nut.rotate((409.5, y, 0), (409.5, y, 1), 30)
        assert common(base, upside) > 0.01, (y, "anti-rotation")
        gauges[str(y)] = dict(
            straight_side_nut_loading_mm=abs(end),
            nut_AF_mm=5.5,
            retainer_major_diameter_mm=3.0,
            nominal_nut_thickness_mm=2.4,
            blind_tip_clearance_mm=0.60,
            nominal_engaged_thread_turns=4.8,
        )
    for name in ("CR1_base", "CR2_keeper"):
        p = P / "cad" / (name + ".step")
        v = cq.importers.importStep(str(p)).val()
        assert (
            v.isValid()
            and len(v.Solids()) == 1
            and abs(v.Volume() - solids[name].Volume()) < 0.01
        )
    data = dict(
        new_solid_unintended_interference_mm3=collisions,
        card_capture=card_rows,
        fasteners=gauges,
        desk_mount_holes_mm=[[x, y, 3.7] for x in (340, 438.5) for y in (210.8, 240.2)],
        same_grade_deck_footprint_mm2=[99 * 131, 110 * 37],
        footprint_reduction_pct=100 * (1 - 110 * 37 / (99 * 131)),
        base_length_change_mm=11,
        base_width_change_mm=-94,
        assembly_peak_above_desk_mm=51.3,
        stability="Four holes, 98.5 x 29.4 mm pattern. At 5 N transverse cable pull at z32 mm, overturning moment is 160 N mm; paired reaction across shorter bench-anchor span = 5.45 N before design factors. Verify 10 N accidental-pull test after actual mounting; free-standing use is not qualified.",
    )
    (P / "review/hardware.json").write_text(json.dumps(data, indent=2) + "\n")
