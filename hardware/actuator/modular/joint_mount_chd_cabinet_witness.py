"""Native clearance refinements, cabinet obstruction and fabrication checks."""

import json
import cadquery as cq
from joint_mount_chd_cabinet import DEST, LANES, PANEL
from joint_mount_chd_cabinet_cad import feedthrough, installed, path_wire
from joint_mount_chd_power_clamp import SPLIT, Z0, block
from joint_mount_chd_middle_cad import nearest
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_root_cable import BASE
from joint_mount_chd_swept_stock import stock
from kit import Layout


def run():
    rec = json.loads((DEST / "sweep.json").read_bytes())
    arm, moving = assemble(
        list(stock()), Layout.read(BASE / "layout.json"), [62, 36, 18, 0]
    )
    arm_by_name = dict(arm)
    wires = [path_wire(y) for y in LANES]
    pairs = []
    refined = {}
    for row in rec["rigid"]:
        if min(row["feeds_mm"]) < 3:
            assert row["group"] == "0-fixed", row
            refined[row["name"]] = [w.distance(arm_by_name[row["name"]]) for w in wires]
        pairs.extend(refined.get(row["name"], row["feeds_mm"]))
    front = feedthrough()
    miscut = block(-54, SPLIT - 45, Z0 - PANEL, 54, SPLIT + 45, Z0)
    slot = (
        cq.Workplane("XY")
        .workplane(offset=Z0 - PANEL - 1)
        .center(0, SPLIT + 3)
        .slot2D(46, 12)
        .extrude(PANEL + 2)
        .val()
    )
    bad = installed({"panel": miscut.cut(slot)})["panel"]
    fixtures = []
    for h in (65, 35):
        stand = cq.Solid.makeBox(12, 12, h, cq.Vector(-211, -1, 0))
        clear = [w.distance(stand) for w in wires]
        hits = [
            w.intersect(stand).Volume() if d < 1e-6 else 0.0
            for w, d in zip(wires, clear)
        ]
        fixtures.append(
            dict(
                height_mm=h,
                wire_gaps_mm=clear,
                wire_intersections_mm3=hits,
                rigid_at_focus=nearest(stand, arm),
                moving_cables_at_focus_mm=min(
                    c.distance(stand) for c in moving.values()
                ),
            )
        )
    # The final driver approach is axial. Cylinders enclose a 10 mm diameter driver nose.
    panel = front["panel"]
    drivers = []
    for sign in (-1, 1):
        cap = cq.Solid.makeCylinder(
            5, 45, cq.Vector(sign * 26, SPLIT + 13, 66), cq.Vector(0, 1, 0)
        )
        back = cq.Solid.makeCylinder(
            5, 45, cq.Vector(sign * 24, SPLIT - 15, Z0 - PANEL - 4), cq.Vector(0, 0, -1)
        )
        drivers.extend(
            [
                dict(type="cap", gap_mm=cap.distance(panel)),
                dict(
                    type="panel",
                    gap_mm=nearest(
                        back,
                        [
                            (k, v)
                            for k, v in front.items()
                            if not k.startswith("panel-screw-")
                        ],
                    )["gap_mm"],
                ),
            ]
        )
    fault = [w.intersect(bad).Volume() for w in wires]
    result = dict(
        native_refinements=refined,
        all_rigid_lead_bound_mm=min(pairs),
        all_rigid_panel_bound_mm=min(row["panel_mm"] for row in rec["rigid"]),
        minimum_moving_cable_bound_mm=min(
            min(row["feeds_mm"]) for row in rec["moving"].values()
        ),
        panel_cutout_shift_mm=3.0,
        shifted_cutout_overlaps_mm3=fault,
        stand_witnesses=fixtures,
        driver_clearance=drivers,
    )
    assert (
        min(pairs) > 0
        and min(fault) > 0
        and fixtures[0]["wire_intersections_mm3"][2] > 0
        and min(fixtures[1]["wire_gaps_mm"]) > 0
    )
    assert min(r["gap_mm"] for r in drivers) > 0
    (DEST / "installation-check.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
