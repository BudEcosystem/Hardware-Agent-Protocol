"""Build one repeated passive termination PCB for both ends of the sensor line."""

import json
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
ACTUATOR = HERE.parents[2]
DRUM_PARENT = HERE.parents[1] / "workcell/direct_access/transmission/loaded_stop"
sys.path[:0] = [str(ACTUATOR / "pcb"), str(DRUM_PARENT)]
from circuit import Board, Resolved
from drum_brake.run_permit.board import populate
from kicad_writer import uid, write_pcb, write_project, write_schematic
from sexpr import Q, dumps, find, find_all, loads


def generate():
    b = Board("index-line", "Index sensor line termination", (39, 32), zone_nets=[])
    nets = ["LINE", "P2", "P3"]
    pins = {
        "Terminal": [(s, "passive") for s in nets],
        "R": [("1", "passive"), ("2", "passive")],
    }
    block = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-3-5.08_1x03_P5.08mm_Horizontal"
    defs = [
        (
            "J1",
            "Terminal",
            block,
            "MKDS 1.5/3",
            "Phoenix Contact",
            "1715734",
            (12, 25),
            nets,
        )
    ]
    for ref, xy, ab, options in [
        ("R1", (10, 16), ["LINE", "P2"], "4k7 / 3k3"),
        ("R2", (10, 8), ["LINE", "MID"], "750 / 4k99"),
        ("R4", (20, 8), ["MID", "P3"], "750 / 4k99"),
        ("R3", (25, 16), ["P2", "P3"], "DNP / 7k87"),
        ("R5", (25, 12), ["P2", "P3"], "DNP / 7k87"),
    ]:
        defs.append(
            (
                ref,
                "R",
                "Resistor_SMD:R_2512_6332Metric",
                options,
                "see assembly BOM",
                "field / cabinet",
                xy,
                ab,
            )
        )
    populate(b, pins, defs, HERE, "IndexLine", "Field / cabinet population")
    resolved = Resolved(b)
    tracks = []

    def trace(net, points):
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            tracks.append(
                dict(net=net, layer="F.Cu", w=0.5, x1=x1, y1=y1, x2=x2, y2=y2)
            )

    trace("LINE", [(12, 25), (7.0375, 20.0375), (7.0375, 16), (7.0375, 8)])
    trace("MID", [(12.9625, 8), (17.0375, 8)])
    trace(
        "P2",
        [(17.08, 25), (17.08, 20.1175), (12.9625, 16), (22.0375, 16), (22.0375, 12)],
    )
    trace(
        "P3",
        [
            (22.16, 25),
            (27.9625, 19.1975),
            (27.9625, 16),
            (27.9625, 12),
            (27.9625, 9.9625),
            (26, 8),
            (22.9625, 8),
        ],
    )
    pcb = HERE / "index-line.kicad_pcb"
    write_pcb(b, resolved, pcb, tracks)
    tree = loads(pcb.read_text())
    for x, y in [(3, 3), (36, 29)]:
        tree.append(
            loads(
                f'(gr_circle (center {100+x} {100+y}) (end {101.6+x} {100+y}) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts") (uuid {uid(b.name,"mount",str(x))}))'
            )
        )
    for label, x, y in [
        ("R1", 10, 13.5),
        ("R2", 10, 5.5),
        ("R4", 20, 5.5),
        ("R3", 30.5, 16),
        ("R5", 30.5, 12),
        ("1", 12, 18.7),
        ("2", 17.08, 18.7),
        ("3", 22.16, 18.7),
        ("INDEX LINE D", 29, 3),
    ]:
        tree.append(
            loads(
                f'(gr_text "{label}" (at {100+x} {100+y}) (layer "F.SilkS") (uuid {uid(b.name,"label",label)}) (effects (font (size 0.85 0.85) (thickness 0.14))))'
            )
        )
    pcb.write_text(dumps(tree) + "\n")
    sch = HERE / "index-line.kicad_sch"
    write_schematic(b, resolved, sch, b.name)
    tree = loads(sch.read_text())
    find(tree, "paper")[1] = Q("A4")
    find(find(tree, "title_block"), "rev")[1] = Q("D")
    notes = [
        (30, "Assembly and inspection"),
        (
            43,
            "One field and one cabinet board per signal. Fit the values shown in that order.",
        ),
        (51, "FIELD P2 is local +24 V. P3 is the black PNP amplifier lead."),
        (59, "CABINET P2 is field 0 V. P3 is the assigned analogue input."),
        (67, "Connect LINE on the two boards. Leave R3 and R5 empty in FIELD."),
        (84, "Unpowered, disconnected board check"),
        (96, "Measure J1 pin pairs in order 1-2, 1-3, 2-3."),
        (104, "FIELD nominal: 4.700, 1.500, 6.200 kilohms."),
        (112, "CABINET nominal: 2.667, 4.194, 3.036 kilohms."),
        (120, "Record component tolerance and meter uncertainty with the readings."),
    ]
    for y, label in notes:
        tree.append(
            [
                "text",
                Q(label),
                ["exclude_from_sim", "no"],
                ["at", 105, y, 0],
                [
                    "effects",
                    ["font", ["size", 1.5, 1.5]],
                    ["justify", "left", "bottom"],
                ],
                ["uuid", uid(b.name, "assembly note", label)],
            ]
        )
    find(find(tree, "title_block"), "comment")[2] = Q(
        "Values shown FIELD / CABINET. Pin 1 line, pin 2 +24V / 0V, pin 3 PNP / AI."
    )
    for obj in find_all(tree, "symbol"):
        x, y = map(float, find(obj, "at")[1:3])
        for prop in find_all(obj, "property"):
            if prop[1] in ("Reference", "Value"):
                find(prop, "at")[1:3] = [
                    x + 7.62,
                    y + (2.54 if prop[1] == "Value" else 0),
                ]
    sch.write_text(dumps(tree) + "\n")
    pro = HERE / "index-line.kicad_pro"
    write_project(b, pro)
    config = json.loads(pro.read_text())
    config["board"]["design_settings"].pop("rule_severities", None)
    config["erc"].pop("rule_severities", None)
    pro.write_text(json.dumps(config, indent=2) + "\n")
    shutil.copyfile(
        DRUM_PARENT / "drum_brake/run_permit/electronics/footprint-license.txt",
        HERE / "footprint-license.txt",
    )


if __name__ == "__main__":
    generate()
