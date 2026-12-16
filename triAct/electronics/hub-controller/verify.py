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
STEM = "hub-controller"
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
        for i in range(1,9):
            axis=f"AX{i:02d}"
            match(f"J{i}",range(1,8),f"P12 PGND V3V3 BUS_TX {axis}_RX {axis}_DIR {axis}_PERMIT")
            field=[axis+"_"+n for n in ("LOG12","RTN","RS485_P","RS485_N","VM_SW")]
            for pin,net in enumerate(field,1):
                assert {pair for pair,value in observed.items() if value==net}=={
                    (f"J{i+10}",str(pin)),("J20",str((i-1)*5+pin))}
            logic="U5" if i<5 else "U6"
            pins=[(1,2,3),(4,5,6),(9,10,8),(12,13,11)][(i-1)%4]
            latch="FOCUS_Q" if i<=2 else "GLOBAL_Q"
            match(logic,pins,f"RQ{i} {latch} {axis}_PERMIT")
        match("J20",range(41,45),"DATUM_SEND DATUM_RETURN CEILING_SEND CEILING_RETURN")
        match("J21",[1,2],"SUPPLY_IN PGND")
        match("J22",[1,2],"P12 PGND")
        match("J23",[1,2],"L12_RAW L_GND")
        match("J24",range(1,7),"L_CTRL H_GND L_P L_N L_MOTION L_GND")
        match("J25",range(1,5),"P12 STOP_CONTACT P12 ARM_CONTACT")
        match("U7",[1,2,13,12,3,4,5,6,9,10,8],
              "STOP_OK VIN_OK WDO_OK GLOBAL_OK GLOBAL_OK DATUM_OK CEILING_OK FOCUS_OK GLOBAL_Q LOADER_REQ LOADER_GO")
        match("U8",[1,2,3,5,13,12,11,9],"GLOBAL_OK V3V3 ARM_EDGE GLOBAL_Q FOCUS_OK V3V3 ARM_EDGE FOCUS_Q")
        match("U9",[3,5,6,7],"V3V3 V3V3 HEARTBEAT WDO_OK")
        match("U10",[1,5,6],"VIN_OK VIN_DIV V3V3")
        match("U17",[2,3,4,5,6,9,12,13,16],"PGND LD_RX LD_DE LD_DE LD_TX H_GND L_P L_N H5")
        match("U18",[2,4,5,7,8],"LOADER_GO PGND L_GND LD_ENABLE L5")
        match("K1",range(1,6),"L_MOTION L12_RAW L_PROT LD_BLEED LD_COIL")
        match("U19",[1,2,7,8,9,15,16],"H_RAW H_RAW - H_GND H_GND L_CTRL L_CTRL")
        match("U20",[1,2,7,8,9,15,16],"L12_RAW L12_RAW LD_SHDN L_GND L_GND L_PROT L_PROT")
        match("RS1",[1,2],"VIN_FUSED P12")
        match("U14",[1,3,4],"MAIN_CURRENT VIN_FUSED P12")
        import check_carrier
        mechanics=check_carrier.check()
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
            "mating_board_and_copper": mechanics,
            "axis_field_circuits_with_exactly_two_nodes": 40,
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
            cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "front",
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
                "F.Fab,F.Silkscreen,F.Cu,In1.Cu,In2.Cu,B.Cu,B.Silkscreen",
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
