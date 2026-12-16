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
STEM = "axis-power-loader"
PCB = BASE / (STEM + ".kicad_pcb")
SCH = BASE / (STEM + ".kicad_sch")
LAYERS = "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts"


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
        match("J1",range(1,8),"MOT12 MRET V3_PRI TXD RXD DIR_EN HARD_PERMIT")
        match("J2",range(1,6),"LOG12 RTN RS485_P RS485_N VM_SW")
        match("U1",[1,2,3,5,6,7,8],"MRET MOT_PROT - - MOT_ISO12 RTN -")
        match("U3",range(1,17),"V3_PRI MRET RXD DIR_EN DIR_EN TXD - MRET RTN - - RS485_P RS485_N - RTN V3_SEC")
        for ref, output in [("U4","VM_EN"), ("U5","RELAY_EN")]:
            match(ref,range(1,9),"V3_PRI HARD_PERMIT V3_PRI MRET RTN "+output+" - V3_SEC")
        match("U6",range(1,18),"HK_ISO12 HK_ISO12 UV_L - RTN MODE_L V3_SEC RTN RTN - ILIM_L SLEW_L - - LOG12 LOG12 RTN")
        match("U7",range(1,18),"MOT_ISO12 MOT_ISO12 UV_M - RTN MODE_M MOTION_SHDN RTN RTN - ILIM_M SLEW_M - - VM_FUSE VM_FUSE RTN")
        match("K1",[1,2,5,6,9,10],"DUMP MOT_ISO12 VM_SW VM_SW COIL_LO VM_FUSE")
        match("Q1",range(1,4),"GATE LOGIC_OK_RETURN COIL_LO")
        match("D1",range(1,3),"MOT_ISO12 COIL_LO")
        match("R16",range(1,3),"DUMP RTN")
        match("J3",[1,2],"HK12 HRET")
        match("U8",[1,2,3,5,6,7,8],"HRET HK_PROT - - HK_ISO12 RTN -")
        match("U2",[1,2,3],"HK_ISO12 RTN V3_SEC")
        match("Q2",[1,2,3],"VM_EN LOGIC_OK_RETURN MOT_GATE")
        match("Q3",[1,2,3],"MOT_GATE MOT_ISO12 MOT_LOCAL_EN")
        match("Q4",[1,2,3],"LOG_OK RTN LOGIC_OK_RETURN")
        match("D2",[1,2],"HK_PROT HK12")
        match("D3",[1,2],"MOT_PROT MOT12")
        for ref, nets in {"R17":"MOT_GATE MOT_ISO12","R18":"MOT_LOCAL_EN MOTION_SHDN","R19":"MOTION_SHDN RTN","R20":"LOG12 LOG_OK","R21":"LOG_OK RTN"}.items():match(ref,[1,2],nets)
        # The two physical supply branches may share secondary RTN only. Each
        # converter input return has exactly its keyed connector, filter, and
        # own primary winding; MRET also supplies the local signal-side ICs.
        assert {r for (r,p),n in observed.items() if n=="HRET"}=={"J3","U8","C16"}
        assert {r for (r,p),n in observed.items() if n=="HK12"}=={"J3","D2"}
        assert {r for (r,p),n in observed.items() if n=="MOT12"}=={"J1","D3"}
        assert {r for (r,p),n in observed.items() if n=="HK_ISO12"}=={"U8","U2","U6","R7","C7","C11"}
        assert {r for (r,p),n in observed.items() if n=="MOT_ISO12"}=={"U1","R11","U7","Q3","R17","K1","D1","C8"}
        with (BASE / "bom.csv").open(newline="") as stream:
            bom = {row["Reference"]: row for row in csv.DictReader(stream)}
        for ref, value in {"R3":"120R","R9":"402k","R10":"120k","R13":"402k","R14":"40.2k","R16":"22R pulse"}.items():
            assert bom[ref]["Value"] == value, (ref,bom[ref])
        from power_check import run as calculate_operating_points
        from geometry import check_layout
        geometry = check_layout(PCB)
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
            "track_segments": segments,
            "copper_and_packaging": geometry,
            "operating_points": calculate_operating_points(),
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
                ".g1",
                ".g2",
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
                "F.Fab,B.Fab,F.Silkscreen,F.Cu,In1.Cu,In2.Cu,B.Cu,B.Silkscreen",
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
