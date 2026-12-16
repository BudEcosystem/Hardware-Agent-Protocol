"""Reopen the PCB, compare every schematic terminal and verify material copper in the plots."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET
import zipfile

import pcbnew

BASE = Path(__file__).resolve().parent
REVIEW = BASE / "review"
PCB = BASE / "dock-reader.kicad_pcb"
SCH = PCB.with_suffix(".kicad_sch")
ARCHIVE = BASE / "fab/gerbers-drill.zip"
sys.path.insert(0, str(BASE.parent / "dry-build"))


def cli(*args):
    subprocess.run(["kicad-cli", *map(str, args)], capture_output=True, check=True)


def main(export):
    from copper import audit

    board = pcbnew.LoadBoard(str(PCB))
    with (BASE / "connections.csv").open() as f:
        target = {(r["Reference"], r["Pin"]): r["Net"] for r in csv.DictReader(f)}
    pads = {
        (f.GetReference(), p.GetNumber()): p.GetNetname().lstrip("/")
        for f in board.GetFootprints()
        for p in f.Pads()
        if p.GetNumber()
    }
    with tempfile.TemporaryDirectory() as folder:
        scratch = Path(folder)
        erc, drc, xml = (scratch / n for n in ("erc.json", "drc.json", "board.xml"))
        cli("sch", "erc", "--exit-code-violations", "--format", "json", "-o", erc, SCH)
        cli(
            "pcb",
            "drc",
            "--exit-code-violations",
            "--all-track-errors",
            "--schematic-parity",
            "--format",
            "json",
            "-o",
            drc,
            PCB,
        )
        cli("sch", "export", "netlist", "--format", "kicadxml", "-o", xml, SCH)
        nodes = {
            (p.get("ref"), p.get("pin")): n.get("name").lstrip("/")
            for n in ET.parse(xml).findall(".//nets/net")
            for p in n.findall("node")
        }
        assert target == pads == nodes
        if export:
            plots = scratch / "plots"
            cli(
                "pcb",
                "export",
                "gerbers",
                "--precision",
                "6",
                "--layers",
                "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts",
                "-o",
                str(plots) + "/",
                PCB,
            )
            cli(
                "pcb",
                "export",
                "drill",
                "--excellon-separate-th",
                "-o",
                str(plots) + "/",
                PCB,
            )
            cli(
                "pcb",
                "export",
                "pos",
                "--format",
                "csv",
                "--units",
                "mm",
                "--side",
                "both",
                "-o",
                plots / "placement.csv",
                PCB,
            )
            cli("pcb", "export", "ipcd356", "-o", plots / "dock-reader.d356", PCB)
            ARCHIVE.parent.mkdir(exist_ok=True)
            with zipfile.ZipFile(ARCHIVE, "w", zipfile.ZIP_DEFLATED) as z:
                for file in sorted(plots.iterdir()):
                    z.write(file, file.name)
            cli("sch", "export", "pdf", "-o", REVIEW / "schematic.pdf", SCH)
            cli(
                "pcb",
                "export",
                "pdf",
                "--mode-multipage",
                "--layers",
                "F.Fab,F.Cu,B.Cu",
                "--common-layers",
                "Edge.Cuts",
                "-o",
                str(scratch) + "/",
                PCB,
            )
            (REVIEW / "board-layers.pdf").write_bytes(
                (scratch / "dock-reader.pdf").read_bytes()
            )
            for file in (erc, drc):
                (REVIEW / file.name).write_bytes(file.read_bytes())
    result = {
        "kicad": pcbnew.Version(),
        "terminals": len(nodes),
        "schematic_parity_errors": 0,
        "unrouted": 0,
        "copper": audit(PCB, ARCHIVE),
        "sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (SCH, PCB, ARCHIVE)
        },
    }
    if export:
        (REVIEW / "board.json").write_text(json.dumps(result, indent=2) + "\n")
    else:
        assert result == json.loads((REVIEW / "board.json").read_text())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    main(parser.parse_args().export)
