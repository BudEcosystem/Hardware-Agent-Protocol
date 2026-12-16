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
STEM = "pod-internal"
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
        match("J1",range(1,7),"LOG12 RTN RS485_P RS485_N VM_SW -")
        match("J2",range(1,5),"A1 A2 B1 B2")
        for i in (8,9):
            match("U"+str(i),range(1,5),"RTN "+("ENC_A_IN" if i==8 else "ENC_B_IN")+f" LED_{i} RTN")
        match("U3",range(1,7),"BOOT RTN V3V3 LOG12 LOG12 BUCK_SW")
        match("L1",[1,2],"BUCK_SW V3V3")
        match("C17",[1,2],"BOOT BUCK_SW")
        match("R26",[1,2],"V3V3 LED_8");match("R27",[1,2],"V3V3 LED_9")
        match("J4",range(1,6),"V3V3 SWDIO SWCLK NRST RTN")
        match("U4",[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17],
              "VM_SW RTN A1 A2 B2 B1 RTN DVDD VREF DVDD DVDD DVDD STEP_DRV DIR_DRV EN_FLT SLEEP_N RTN")
        match("U5",range(1,7),"SLEEP_N RTN V3V3 - UV_DIV V3V3")
        match("U1",range(7,17),"ENC_A ENC_B UART_TX UART_RX VM_ADC FAULT_H STEP_MCU DIR_MCU ARM_H TX_EN")
        match("Q1",range(1,4),"LOCK_GATE RTN SLEEP_N")
        match("Q2",range(1,4),"ARM_H RTN LOCK_GATE")
        original={}
        with (BASE.parent/"rotary-pod/connections.csv").open(newline="") as stream:
            for row in csv.DictReader(stream): original[(row["Reference"],row["Pin"])]=row["Net"]
        kept=[ref for ref in ["U1","U2","U4","U5","U6","U7","Q1","Q2","Q3","J1","J2","J4"]]
        common={key:value for key,value in original.items() if key[0] in kept}
        assert all(observed[k]==v for k,v in common.items())
        for r in ["R"+str(i) for i in range(1,26)]:
            assert [original[r,str(j)] for j in (1,2)]==[observed[r,str(j)] for j in (1,2)]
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
            "unchanged_pin_checks_for_MCU_driver_and_service_interfaces":len(common),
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
