"""Run with Python 3 and KiCad 9 on PATH. Update fab files with --export."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

BASE = Path(__file__).resolve().parent
STEM = "focus-reader"
PCB = BASE / (STEM + ".kicad_pcb")
SCH = BASE / (STEM + ".kicad_sch")
LAYERS = "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts"


def cli(*args):
    result = subprocess.run(
        ["kicad-cli", *map(str, args)], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export",
        action="store_true",
        help="regenerate manufacturing plots, PDFs and signed-by-hash report",
    )
    export = parser.parse_args().export
    fab, review = BASE / "fab", BASE / "review"
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for name, args, src in [
            ("erc", ["sch", "erc"], SCH),
            ("drc", ["pcb", "drc", "--schematic-parity", "--all-track-errors"], PCB),
        ]:
            cli(
                *args,
                "--exit-code-violations",
                "--format",
                "json",
                "-o",
                t / (name + ".json"),
                src,
            )
        erc = json.loads((t / "erc.json").read_text())
        drc = json.loads((t / "drc.json").read_text())
        assert all(not sheet["violations"] for sheet in erc["sheets"])
        assert all(
            not drc[key]
            for key in ("violations", "unconnected_items", "schematic_parity")
        )
        cli(
            "sch",
            "export",
            "netlist",
            "--format",
            "kicadxml",
            "-o",
            t / "netlist.xml",
            SCH,
        )
        with (BASE / "connections.csv").open(newline="") as stream:
            expected = {(row["Reference"], row["Pin"]):row["Net"] for row in csv.DictReader(stream)}
        nets = ElementTree.parse(t / "netlist.xml").findall("./nets/net")
        observed = {}
        for net in nets:
            label = net.attrib["name"].lstrip("/")
            nodes = net.findall("node")
            if label.startswith("unconnected-"):
                assert len(nodes) == 1
                label = "-"
            for node in nodes:
                key = node.attrib["ref"], node.attrib["pin"]
                assert key not in observed, key
                observed[key] = label
        assert observed == expected, (observed.items() ^ expected.items())
        def match(ref, pins, names):
            assert [observed[(ref,str(i))] for i in pins] == names.split(), ref
        match('J1',range(1,5),'HEAD_A HEAD_K HEAD_C GND')
        match('J2',range(1,4),'PARK_DRIVE PARK_NC PARK_NO')
        match('U1',[4,5,6,7,31,32,33,34,36],'GP2_GATE GP3_DRIVE GP4_NC GP5_NO ADC0_C ADC1_SHUNT GND ADC2_A 3V3')
        match('Q1',[1,2,3],'GATE SHUNT HEAD_K')
        match('U1',[40],'VBUS')
        match('U2',range(1,6),'BOOST_SW GND WET_FB VBUS VBUS')
        match('U3',range(1,7),'NC_INV GND NO_INV GP5_NO 3V3 GP4_NC')
        match('Q2',[1,2,3],'WET_PG WET_RAIL WET_FWD')
        match('Q3',[1,2,3],'WET_EN GND WET_PG')
        match('Q4',[1,2,3],'NC_GATE GND NC_INV')
        match('Q5',[1,2,3],'NO_GATE GND NO_INV')
        for ref,nets in {'D1':'WET_RAIL BOOST_SW','D2':'WET_LIMIT WET_FWD','L1':'VBUS BOOST_SW',
                         'C4':'VBUS GND','C5':'WET_RAIL GND','C6':'WET_RAIL WET_FB','C7':'3V3 GND'}.items():
            match(ref,[1,2],nets)
        for ref,pair in {
          'R1':'3V3 HEAD_A','R2':'SHUNT GND','R3':'GP2_GATE GATE','R4':'GATE GND',
          'R5':'3V3 HEAD_C','R6':'HEAD_C ADC0_C','R7':'SHUNT ADC1_SHUNT','R8':'HEAD_A ADC2_A',
          'R9':'WET_LIMIT PARK_DRIVE','R19':'WET_LIMIT PARK_DRIVE','R10':'PARK_NC GND','R11':'PARK_NO GND',
          'R12':'PARK_NC NC_GATE','R13':'PARK_NO NO_GATE','R14':'WET_RAIL WET_FB','R15':'WET_FB GND','R16':'WET_PG WET_RAIL','R17':'GP3_DRIVE WET_EN','R18':'WET_EN GND','R20':'PARK_DRIVE GND','R21':'NC_INV 3V3','R22':'NO_INV 3V3','C1':'ADC0_C GND','C2':'ADC1_SHUNT GND','C3':'ADC2_A GND'}.items():
            match(ref,[1,2],pair)
        assert all('DATUM' not in net and 'CEILING' not in net and 'VM_SW' not in net for net in observed.values())
        text = PCB.read_text()
        segments, vias = len(re.findall(r"\(segment\s", text)), len(
            re.findall(r"\(via\s", text)
        )
        assert segments > 100
        result = {
            "kicad_version": drc["kicad_version"],
            "connected_signal_nets": len(set(observed.values()) - {"-"}),
            "pin_assignments_checked": len(observed),
            "unconnected": 0,
            "erc_violations": 0,
            "drc_violations": 0,
            "schematic_pcb_parity_violations": 0,
            "optical_header_pins": 4,
            "park_header_pins":3,
            "track_segments": segments,
            "vias": vias,
            "sha256": {p.name: digest(p) for p in [PCB, SCH, BASE / "connections.csv", BASE / "bom.csv"]},
        }
        if export:
            fab.mkdir(exist_ok=True)
            review.mkdir(exist_ok=True)
            plot = t / "plot"
            plot.mkdir()
            cli(
                "pcb",
                "export",
                "gerbers",
                "--layers",
                LAYERS,
                "--precision",
                "6",
                "-o",
                str(plot) + "/",
                PCB,
            )
            cli(
                "pcb",
                "export",
                "drill",
                "--format",
                "excellon",
                "--drill-origin",
                "absolute",
                "--excellon-separate-th",
                "--excellon-units",
                "mm",
                "-o",
                str(plot) + "/",
                PCB,
            )
            cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both",
                "-o", plot / (STEM + "-positions.csv"), PCB)
            cli("pcb", "export", "ipcd356", "-o", plot / (STEM + ".d356"), PCB)
            suffixes = {p.suffix for p in plot.iterdir()}
            assert {
                ".gtl",
                ".gbl",
                ".gts",
                ".gbs",
                ".gto",
                ".gtp",
                ".gbp",
                ".gbo",
                ".gm1",
                ".drl",
                ".d356",
            } <= suffixes, suffixes
            drill_files = list(plot.glob("*.drl"))
            assert any("NPTH" in p.name for p in drill_files) and any(
                "PTH" in p.name and "NPTH" not in p.name for p in drill_files
            )
            with zipfile.ZipFile(
                fab / "gerbers-drill.zip", "w", zipfile.ZIP_DEFLATED
            ) as z:
                for p in sorted(plot.iterdir()):
                    z.write(p, p.name)
            cli("sch", "export", "pdf", "-o", review / "schematic.pdf", SCH)
            cli(
                "pcb",
                "export",
                "pdf",
                "--mode-multipage",
                "--layers",
                "F.Fab,B.Fab,F.Silkscreen,F.Cu,B.Cu,B.Silkscreen",
                "--common-layers",
                "Edge.Cuts",
                "-o",
                t / "layers",
                PCB,
            )
            (review / "board-layers.pdf").write_bytes((t / "layers" / (STEM + ".pdf")).read_bytes())
            for name in ("erc", "drc"):
                (review / (name + ".json")).write_bytes(
                    (t / (name + ".json")).read_bytes()
                )
            result["sha256"]["gerbers-drill.zip"] = digest(fab / "gerbers-drill.zip")
            (review / "verification.json").write_text(
                json.dumps(result, indent=2) + "\n"
            )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
