"""Export the CHD25 six-branch cabinet feed-through layout. All dimensions in mm."""

import argparse
import csv
from itertools import product
import json
from pathlib import Path

import cadquery as cq
import ezdxf
from matplotlib import pyplot as plt
from matplotlib.patches import Circle, Rectangle

from joint_mount_chd_terminal_tray_cad import (
    PITCH,
    RAIL_X,
    PLATE_Z,
    FACE_Z,
    FAR_X,
    PORT_X,
    PORT_OFFSET,
    block,
    box,
    cylinder,
    native_check,
    rail,
)

DEST = Path(__file__).resolve().parent / "generated/post-mount/chd-25/terminal-tray"
PLATE_CENTER = -431
RAIL_LENGTH = 104
FASTENER_Y = 46
DRIVER_RADIUS = 5
END_WIDTH = 5.15
COVER = 2.2
BANK_WIDTH = 12 * PITCH + 2 * END_WIDTH + COVER
FIRST = -BANK_WIDTH / 2 + END_WIDTH + COVER
MOUNTS = [(x, y, 2.75) for x, y in product((-80, 80), (-46, 46))]
FRAME_OFFSET = (-PLATE_CENTER, 0, 2 - PLATE_Z)
RAIL_LOCAL = round(RAIL_X - PLATE_CENTER, 3)
RAIL_HOLES = [(RAIL_LOCAL, y, 2.25) for y in (-FASTENER_Y, FASTENER_Y)]


def table(name, header, rows):
    with (DEST / name).open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def make_drawing(stations):
    fig, (plan, info) = plt.subplots(
        1, 2, figsize=(11.69, 6.2), gridspec_kw={"width_ratios": [1.4, 1]}
    )
    fig.suptitle(
        "Six-axis arm  |  Cabinet DC feed-through tray", fontsize=20, x=0.07, ha="left"
    )
    plan.set_aspect("equal")
    plan.add_patch(Rectangle((-89, -54), 178, 108, fc="#eef3f4", ec="#31464b"))
    plan.add_patch(
        Rectangle((RAIL_LOCAL - 17.5, -52), 35, 104, fc="#c3cdd0", ec="#54666a")
    )
    for x, y, r in MOUNTS + RAIL_HOLES:
        plan.add_patch(Circle((x, y), r, fc="white", ec="#253f46"))
    for i, y in enumerate(stations, 1):
        plan.add_patch(
            Rectangle(
                (PORT_X + PORT_OFFSET - 48.6 - PLATE_CENTER, y - 2.75),
                48.6,
                PITCH,
                fc="#d9e2de",
                ec="#586661",
                lw=0.6,
            )
        )
        for x in (FAR_X, PORT_X):
            plan.add_patch(Circle((x - PLATE_CENTER, y), 1.7, color="#4f5653"))
        plan.text(RAIL_LOCAL, y, str(i), fontsize=6.8, ha="center", va="center")
    for y, width in [
        (-BANK_WIDTH / 2, END_WIDTH),
        (FIRST - COVER, COVER),
        (FIRST + 12 * PITCH, END_WIDTH),
    ]:
        plan.add_patch(
            Rectangle(
                (PORT_X + PORT_OFFSET - 48.6 - PLATE_CENTER, y),
                48.6,
                width,
                fc="#d6b982",
                ec="#665638",
                lw=0.65,
            )
        )
    plan.text(39, 18, "X1\n1–12", fontsize=15, ha="center")
    plan.text(40, -15, "Panel on left\nArm on right", ha="center")
    plan.set(
        xlim=(-96, 96),
        ylim=(-62, 62),
        xlabel="Backplate X (mm)",
        ylabel="Backplate Y (mm)",
    )
    info.axis("off")
    info.text(0, 0.91, "Panel fabrication", fontsize=15, weight="bold")
    info.text(
        0,
        0.82,
        "Backplate 178 × 108 × 2 mm\n4 × Ø5.5 on 160 × 92 mm mounting pattern\nRail 104 mm, 2 × Ø4.5 at 92 mm spacing\nOrigin at plate center. See DXF for hole centers.",
        va="top",
        linespacing=1.5,
    )
    info.text(0, 0.50, "Connection order along +Y", fontsize=15, weight="bold")
    info.text(
        0,
        0.42,
        "J1       1+    2−                 J4       7+     8−\nJ2       3+    4−                 J5       9+   10−\nJ3       5+    6−                 J6     11+   12−",
        va="top",
        linespacing=1.6,
    )
    info.text(
        0,
        0.17,
        "Feed each odd position from its own protected output.\nEach even position carries its joint’s DC return.\nUse the wiring schedule for the two sides of X1.",
        va="top",
        fontsize=9,
        linespacing=1.5,
    )
    fig.subplots_adjust(left=0.07, right=0.98, wspace=0.12)
    fig.savefig(DEST / "tray-layout.pdf")
    plt.close(fig)


def generate(supplier):
    DEST.mkdir(parents=True, exist_ok=True)
    plate = cq.Workplane("XY").rect(178, 108).extrude(2)
    for x, y, r in MOUNTS + RAIL_HOLES:
        plate = plate.cut(cylinder(x, y, -1, r, 4))
    plate = plate.val()
    blank = DEST / "backplate.dxf"
    cq.exporters.exportDXF(
        cq.Compound.makeCompound(cq.Workplane(obj=plate).faces(">Z").val().Wires()),
        str(blank),
    )
    drawing = list(ezdxf.readfile(blank).modelspace())
    assert sorted(
        (round(e.dxf.center.x, 3), round(e.dxf.center.y, 3), round(e.dxf.radius, 3))
        for e in drawing
        if e.dxftype() == "CIRCLE"
    ) == sorted(MOUNTS + RAIL_HOLES)
    assert sorted(
        round((e.dxf.end - e.dxf.start).magnitude)
        for e in drawing
        if e.dxftype() == "LINE"
    ) == [108, 108, 178, 178]
    old_frame_rail = rail(RAIL_LENGTH, [(RAIL_X, y, r) for _, y, r in RAIL_HOLES])
    bar = old_frame_rail.translate(FRAME_OFFSET)
    assembly = cq.Assembly(name="CHD25-cabinet-X1")
    assembly.add(plate, name="backplate", color=cq.Color(0.67, 0.72, 0.74))
    assembly.add(bar, name="DIN-rail", color=cq.Color(0.78, 0.81, 0.83))
    stations = [FIRST + i * PITCH + 2.75 for i in range(12)]
    purchased = []
    for i, y in enumerate(stations, 1):
        shape = block(y).translate(FRAME_OFFSET)
        assembly.add(shape, name=f"X1-{i:02d}", color=cq.Color(0.48, 0.53, 0.51))
        purchased.append(shape)

    for name, y, w, h in [
        ("lower-stop", -BANK_WIDTH / 2, END_WIDTH, 37.1),
        ("end-cover", FIRST - COVER, COVER, 29.1),
        ("upper-stop", FIRST + 12 * PITCH, END_WIDTH, 37.1),
    ]:
        top = PLATE_Z + h if name.endswith("stop") else FACE_Z
        shape = box(
            PORT_X + PORT_OFFSET - 48.6,
            y,
            top - (35.3 if name.endswith("stop") else 29.1),
            48.6,
            w,
            35.3 if name.endswith("stop") else 29.1,
        )
        shape = shape.cut(
            box(RAIL_X - 17.6, y - 1, PLATE_Z - 1, 35.2, w + 2, 8.5)
        ).translate(FRAME_OFFSET)
        assembly.add(shape, name=name, color=cq.Color(0.72, 0.63, 0.48))
        purchased.append(shape)

    conservative_width = 12 * 5.2 + COVER + 2 * 5.2

    def tool_gap(y):
        return round(y - conservative_width / 2 - DRIVER_RADIUS, 3)

    assert tool_gap(39) < 0 < tool_gap(FASTENER_Y)
    for _, y, _ in RAIL_HOLES:
        tool = cylinder(RAIL_LOCAL, y, 3, DRIVER_RADIUS, 100)
        assert all(s.distance(tool) > tool_gap(FASTENER_Y) - 1e-6 for s in purchased)
    ordered = sorted(purchased, key=lambda s: s.BoundingBox().ymin)
    for lower, upper in zip(ordered, ordered[1:]):
        assert abs(lower.BoundingBox().ymax - upper.BoundingBox().ymin) < 1e-5
    step = DEST / "six-axis-terminal-tray.step"
    assembly.save(str(step))
    assert len(cq.importers.importStep(str(step)).solids().vals()) == 17
    native = native_check(supplier, old_frame_rail)
    assert all(
        native[k + "_full_pin_envelope_overlap_mm3"] < 1e-6 for k in ["panel", "arm"]
    )
    (DEST / "geometry-check.json").write_text(
        json.dumps(
            dict(
                reimported_solids=17,
                catalog_bank_width_mm=conservative_width,
                native_pitch_bank_width_mm=BANK_WIDTH,
                original_rail_driver_margin_mm=tool_gap(39),
                revised_rail_driver_margin_mm=tool_gap(FASTENER_Y),
                driver_diameter_mm=2 * DRIVER_RADIUS,
                native_representative_block=native,
                scope="Catalog-width sensitivity and rigid envelope tool access. Supplier ports checked on one representative terminal. Physical clip, enclosure and wiring access pending.",
            ),
            indent=2,
        )
        + "\n"
    )

    rows = []
    for i, y in enumerate(stations, 1):
        axis = (i + 1) // 2
        sign = "+" if i % 2 else "-"
        rows.append(
            [
                f"X1-{i:02d}",
                f"P{axis}{sign}",
                f"protected feed {axis}" if i % 2 else f"return {axis}",
                f"J{axis} DC+" if i % 2 else f"J{axis} DC return",
                round(y, 3),
            ]
        )
    table(
        "x1-wiring.csv",
        ["terminal", "wire reference", "panel side", "arm side", "nominal inlet Y mm"],
        rows,
    )
    table(
        "isolated-continuity.csv",
        [
            "disconnected panel lead",
            "disconnected arm lead",
            "expected",
            "observed",
            "instrument / operator",
        ],
        [
            (panel[1], arm[1], "continuity" if panel == arm else "open", "", "")
            for panel, arm in product(rows, repeat=2)
        ],
    )
    table(
        "tray-bom.csv",
        ["item", "quantity", "order or drawing", "assembly note"],
        [
            [
                "feed-through block",
                12,
                "Phoenix Contact 3209510",
                "One separate potential per position",
            ],
            [
                "end cover",
                1,
                "Phoenix Contact 3030417",
                "Install against exposed conductive side. Inspect handedness on sample",
            ],
            ["end bracket", 2, "Phoenix Contact 3022276", "One at each end of bank"],
            [
                "DIN rail",
                1,
                "NS 35 × 7.5 mm solid steel section",
                "Cut to 104 mm and drill 2 × Ø4.5 through web, 6 mm from each end on centerline",
            ],
            [
                "backplate",
                1,
                "2 mm aluminum sheet per backplate.dxf",
                "Deburr and check mounting pattern",
            ],
            [
                "rail fastening set",
                2,
                "M4 screw, nut and locking hardware",
                "Confirm head height and underside access at the panel",
            ],
            [
                "tray mounting set",
                4,
                "M5 fastening hardware and nominal 8 mm standoff",
                "Confirm mounting depth and thread engagement with actual cabinet",
            ],
            [
                "terminal position markers",
                12,
                "X1-01 through X1-12",
                "Index from lower to upper Y as shown",
            ],
            [
                "wire end identifiers",
                48,
                "P1+ through P6− by branch",
                "24 separate conductors on the two sides of X1, both ends marked",
            ],
            [
                "terminal-side wire terminations",
                24,
                "Select with conductors",
                "Select ferrules if applicable to conductor type and section. Drive-side and source-side terminations separate",
            ],
        ],
    )
    make_drawing(stations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "supplier", type=Path, help="Phoenix Contact PT 2.5 order 3209510 supplier STEP"
    )
    generate(parser.parse_args().supplier)
