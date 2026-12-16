"""Reopen both native files with KiCad 9 and verify pin, assembly and package equivalence."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
DONOR = HERE.parent / "pod-internal"
sys.path.insert(0, str(HERE.parents[2] / "hardware/actuator/pcb"))
from sexpr import loads  # noqa: E402

STEM = "pod-phase"
PCB, SCH = [HERE / (STEM + suffix) for suffix in (".kicad_pcb", ".kicad_sch")]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def children(obj, key):
    return [x for x in obj if isinstance(x, list) and x[0] == key]


def layout(path):
    board = loads(path.read_text())
    sites = {}
    for fp in children(board, "footprint"):
        ref = next(c[2] for c in children(fp, "property") if c[1] == "Reference")
        shape = [
            (
                pad[1],
                {
                    k: children(pad, k)
                    for k in ("at", "size", "drill", "layers", "roundrect_rratio")
                },
            )
            for pad in children(fp, "pad")
        ]
        sites[ref] = (
            fp[1],
            children(fp, "at"),
            children(fp, "layer"),
            shape,
            children(fp, "model"),
        )
    edge = [
        x
        for x in board
        if isinstance(x, list)
        and x[0].startswith("gr_")
        and ["layer", "Edge.Cuts"] in x
    ]
    return (
        sites,
        edge,
        children(board, "general")[0],
        len(children(board, "segment")),
        len(children(board, "via")),
    )


def csvmap(path, key):
    with path.open(newline="") as stream:
        return {tuple(row[k] for k in key): row for row in csv.DictReader(stream)}


def cli(*args):
    return subprocess.run(
        ["kicad-cli", *map(str, args)], check=True, capture_output=True, text=True
    ).stdout


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", action="store_true")
    export = ap.parse_args().export
    donor_sites, donor_edge, donor_general, _, _ = layout(
        DONOR / "pod-internal.kicad_pcb"
    )
    sites, edge, general, segments, vias = layout(PCB)
    assert (sites, edge, general) == (donor_sites, donor_edge, donor_general)
    donor_bom = csvmap(DONOR / "bom.csv", ["Reference"])
    bom = csvmap(HERE / "bom.csv", ["Reference"])
    assert donor_bom.keys() == bom.keys()
    assert {k for k in bom if bom[k] != donor_bom[k]} == {("R17",), ("R18",)}
    for ref, value in (("R17", "150"), ("R18", "330")):
        assert bom[(ref,)]["Manufacturer part"] == "RC0603FR-07" + value + "KL"
    fields = ["Reference", "Pin"]
    before = {k: r["Net"] for k, r in csvmap(DONOR / "connections.csv", fields).items()}
    expected = dict(before)
    expected.update(
        {("U1", "1"): "RTN", ("U1", "17"): "BRIDGE_EN_H", ("R17", "1"): "BRIDGE_EN_H"}
    )
    assert expected == {
        k: r["Net"] for k, r in csvmap(HERE / "connections.csv", fields).items()
    }
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        er = work / "erc.json"
        dr = work / "drc.json"
        cli("sch", "erc", "--exit-code-violations", "--format", "json", "-o", er, SCH)
        cli(
            "pcb",
            "drc",
            "--all-track-errors",
            "--schematic-parity",
            "--exit-code-violations",
            "--format",
            "json",
            "-o",
            dr,
            PCB,
        )
        erc, drc = json.loads(er.read_text()), json.loads(dr.read_text())
        assert not any(s["violations"] for s in erc["sheets"])
        assert not any(
            drc[k] for k in ("violations", "unconnected_items", "schematic_parity")
        )
        xml = work / "netlist.xml"
        cli("sch", "export", "netlist", "--format", "kicadxml", "-o", xml, SCH)
        root = ElementTree.parse(xml)
        nets = {}
        for net in root.findall("./nets/net"):
            val = net.attrib["name"].lstrip("/")
            for node in net.findall("node"):
                nets[(node.attrib["ref"], node.attrib["pin"])] = (
                    "-" if val.startswith("unconnected-") else val
                )
        assert nets == expected
        comps = {c.attrib["ref"]: c for c in root.findall("./components/comp")}
        for ref, val in (("R17", "150k"), ("R18", "330k"), ("C11", "47pF")):
            assert comps[ref].findtext("value") == val
        result = {
            "kicad": drc["kicad_version"],
            "erc": 0,
            "drc": 0,
            "unconnected": 0,
            "parity": 0,
            "all_netlist_pins_checked": len(nets),
            "changed_pin_nets": 3,
            "unchanged_footprint_positions_and_pad_shapes": len(sites),
            "unchanged_outline_and_thickness": True,
            "segments": segments,
            "vias": vias,
            "sha256": {
                p.name: digest(p)
                for p in (
                    PCB,
                    SCH,
                    HERE / "bom.csv",
                    HERE / "connections.csv",
                    DONOR / "pod-internal.kicad_pcb",
                )
            },
        }
        if export:
            review = HERE / "review"
            for p in (er, dr):
                (review / p.name).write_bytes(p.read_bytes())
            cli("sch", "export", "pdf", "-o", review / "schematic.pdf", SCH)
            plot = work / "plot"
            plot.mkdir()
            layers = "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.Mask,B.Mask,F.Silkscreen,B.Silkscreen,Edge.Cuts"
            cli(
                "pcb",
                "export",
                "gerbers",
                "--layers",
                layers,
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
                "--excellon-separate-th",
                "--excellon-units",
                "mm",
                "-o",
                str(plot) + "/",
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
                plot / "positions.csv",
                PCB,
            )
            cli("pcb", "export", "ipcd356", "-o", plot / "pod-phase.d356", PCB)
            assert {
                ".gtl",
                ".g1",
                ".g2",
                ".gbl",
                ".gtp",
                ".gbp",
                ".gts",
                ".gbs",
                ".gto",
                ".gbo",
                ".gm1",
                ".d356",
                ".csv",
            } <= {p.suffix for p in plot.iterdir()}
            assert len(list(plot.glob("*.drl"))) == 2
            archive = HERE / "fab/gerbers-drill.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
                for p in sorted(plot.iterdir()):
                    z.write(p, p.name)
            result["sha256"][archive.name] = digest(archive)
            (review / "verification.json").write_text(
                json.dumps(result, indent=2) + "\n"
            )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
