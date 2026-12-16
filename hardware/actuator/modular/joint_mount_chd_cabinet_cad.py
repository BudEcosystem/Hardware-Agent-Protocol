"""Reusable split feedthrough, cutout and installed cabinet leads in native CAD."""

import csv
import json
from itertools import combinations
import cadquery as cq
import numpy as np

from cad import disc, location
from joint_mount_chd_adapter import cap_thread
from joint_mount_chd_cabinet import (
    DEST,
    ENTRY_Z,
    FACE,
    JACKET_MM,
    LANES,
    PANEL,
    route,
)
from joint_mount_chd_power_clamp import (
    SPLIT,
    Z,
    Z0,
    Z1,
    CHANNELS,
    along_y,
    block,
    build as clamp_parts,
    rounded_xz,
)
from joint_mount_chd_middle_cad import nearest
from joint_mount_chd_middle_assembly import export
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_root_cable import BASE
from joint_mount_chd_swept_stock import stock
from kit import Layout


def path_wire(y):
    edges = []
    for edge in route(y):
        a, m, b = [cq.Vector(*p) for p in edge.at([0.0, 0.5, 1.0])]
        edges.append(
            cq.Edge.makeThreePointArc(a, m, b)
            if edge.radius
            else cq.Edge.makeLine(a, b)
        )
    path = cq.Wire.assembleEdges(edges)
    section = cq.Wire.makeCircle(
        JACKET_MM / 2, path.startPoint(), edges[0].tangentAt(0)
    )
    wire = cq.Solid.sweep(section, [], path)
    assert wire.isValid() and np.isclose(path.Length(), sum(e.length for e in route(y)))
    return wire


def feedthrough():
    lower = rounded_xz(-31, SPLIT - 22, Z0, 31, SPLIT, Z1, 2)
    pocket = rounded_xz(-21.1, SPLIT - 5.5, Z - 7.1, 21.1, SPLIT + 5.5, Z + 7.1, 2.1)
    lower = lower.cut(pocket)
    for x in CHANNELS:
        lower = lower.cut(disc(4.2, Z0 - 1, 20, (x, SPLIT)))
    panel = block(-54, SPLIT - 45, Z0 - PANEL, 54, SPLIT + 45, Z0)
    slot = (
        cq.Workplane("XY")
        .workplane(offset=Z0 - PANEL - 1)
        .center(0, SPLIT)
        .slot2D(46, 12, 0)
        .extrude(PANEL + 2)
        .val()
    )
    panel = panel.cut(slot)
    parts = {
        k: v[0]
        for k, v in clamp_parts().items()
        if k in ("jacket-cap", "inner-liner", "outer-liner")
        or k.startswith("cover-screw-")
    }
    for sign in (-1, 1):
        lower = lower.cut(along_y(sign * 26, SPLIT - 11, Z, 1.65, 12))
        pos = (sign * 24, SPLIT - 15)
        lower = lower.cut(disc(1.65, Z0 - 1, 11, pos))
        panel = panel.cut(disc(2.2, Z0 - PANEL - 1, PANEL + 2, pos))
        screw = (
            cap_thread(4, 0, 10, -PANEL)
            .rotate((0, 0, 0), (1, 0, 0), 180)
            .translate((*pos, Z0 - PANEL))
        )
        parts[f"panel-screw-{sign}"] = screw
    return dict(panel=panel, carrier=lower, **parts)


def installed(parts):
    g = np.array(
        [[0, 0, 1, FACE - Z0], [1, 0, 0, 0], [0, 1, 0, ENTRY_Z - SPLIT], [0, 0, 0, 1.0]]
    )
    return {k: v.moved(location(g)) for k, v in parts.items()}


def run():
    parts = feedthrough()
    fixed = installed(parts)
    for name in ("panel", "carrier"):
        cq.exporters.export(fixed[name], str(DEST / (name + ".step")))
        assert (
            len(cq.importers.importStep(str(DEST / (name + ".step"))).val().Solids())
            == 1
        )
    fit = parts["carrier"]
    b = fit.BoundingBox()
    fit.translate((-(b.xmin + b.xmax) / 2, -(b.ymin + b.ymax) / 2, -b.zmin)).exportStl(
        str(DEST / "carrier-fit.stl"), tolerance=0.03, angularTolerance=0.09
    )
    layout = Layout.read(BASE / "layout.json")
    solids = list(stock())
    pose = [62, 36, 18, 0]
    arm, routed = assemble(solids, layout, pose)
    foundation = BASE / "chd-20/foundation"
    supports = [
        (name, cq.importers.importStep(str(foundation / (name + ".step"))).val())
        for name in ("scalloped-foot", "support-plate")
    ]
    leads = {f"feed-{j}": path_wire(y) for j, y in enumerate(LANES, 1)}
    booleans = {}
    for (a, u), (b, v) in combinations(fixed.items(), 2):
        w = u.intersect(v).Volume()
        if w > 1e-5:
            booleans[a + "/" + b] = w
    assert not booleans, booleans
    checks = {}
    for name, wire in leads.items():
        gap = nearest(
            wire, [(k, v) for k, v in arm if not k.startswith("clamp-0-")] + supports
        )
        checks[name] = dict(
            arm_and_foundation=gap,
            root_grip=nearest(
                wire, [row for row in arm if row[0].startswith("clamp-0-")]
            ),
            panel_mm=wire.distance(fixed["panel"]),
            carrier_mm=wire.distance(fixed["carrier"]),
            cover_mm=wire.distance(fixed["jacket-cap"]),
            liner_overlap_mm3=sum(
                wire.intersect(fixed[k]).Volume()
                for k in ("inner-liner", "outer-liner")
            ),
            moving_leads_mm=min(wire.distance(v) for v in routed.values()),
        )
    assert all(
        r["arm_and_foundation"]["gap_mm"] > 0
        and r["root_grip"]["gap_mm"] > 0
        and r["liner_overlap_mm3"] < 1e-4
        for r in checks.values()
    )
    assert all(
        np.isclose(
            wire.distance(other), abs(LANES[i] - LANES[j]) - JACKET_MM, atol=1e-5
        )
        for (i, wire), (j, other) in combinations(enumerate(leads.values()), 2)
    )
    fixture = cq.Assembly(name="Cabinet split feedthrough")
    for k, v in fixed.items():
        fixture.add(v, name=k)
    fixture.export(str(DEST / "assembled-feedthrough.step"))
    export(
        "installed-arm",
        arm + supports,
        dict(
            **routed,
            **leads,
            **{"feedthrough": cq.Compound.makeCompound(list(fixed.values()))},
        ),
        directory=DEST,
    )
    (DEST / "native-fit.json").write_text(
        json.dumps(
            dict(
                pose_deg=pose,
                feedthrough_pieces=len(parts),
                hardware_pair_checks=len(parts) * (len(parts) - 1) // 2,
                lead_checks=checks,
                arm_assembly_solids=len(arm)
                + len(supports)
                + len(routed)
                + len(leads)
                + len(parts),
            ),
            indent=2,
        )
        + "\n"
    )
    with (DEST / "feedthrough-bom.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "quantity", "specification"])
        w.writerows(
            [
                (
                    "panel sample",
                    1,
                    "2 mm sheet, 108 × 90 mm interface coupon; see cutout",
                ),
                ("split carrier", 1, "6061-T6 candidate, four M4 tapped positions"),
                ("jacket cap", 1, "reuse stator clamp cap"),
                (
                    "liner",
                    2,
                    "reuse stator clamp liners; free Ø6.00, nominal installed Ø6.30",
                ),
                ("M4 × 16", 2, "reused clamp cover screw specification"),
                ("M4 × 10", 2, "panel retention, 8 mm nominal engagement"),
                (
                    "continuous power branch",
                    4,
                    "existing branches; no splice at feedthrough",
                ),
            ]
        )
    cq.exporters.export(
        fixed["carrier"],
        str(DEST / "carrier.svg"),
        opt={"projectionDir": (1, -1, 0.6), "showHidden": False},
    )


if __name__ == "__main__":
    run()
