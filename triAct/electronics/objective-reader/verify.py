"""Verify all connections against the five-channel endpoint and export manufacturing files."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
STEM = "objective-reader"
BOARD = ROOT / (STEM + ".kicad_pcb")
SCH = ROOT / (STEM + ".kicad_sch")
REVIEW = ROOT / "review"
FAB = ROOT / "fab/gerbers-drill.zip"
ENDPOINT = ROOT.parents[1] / "design/objective-reader/endpoint"


def run(*args):
    return subprocess.run(
        ["kicad-cli", *(str(s) for s in args)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_netlist(path):
    parts = ET.parse(path)
    observed = {}
    for net in parts.findall("./nets/net"):
        members = net.findall("node")
        name = net.attrib["name"].lstrip("/")
        if name.startswith("unconnected-"):
            assert len(members) == 1
            name = "-"
        for member in members:
            key = member.attrib["ref"], member.attrib["pin"]
            assert key not in observed
            observed[key] = name
    with (ROOT / "connections.csv").open() as stream:
        expected = {
            (p["Reference"], p["Pin"]): p["Net"] for p in csv.DictReader(stream)
        }
    assert expected == observed, observed.items() ^ expected.items()

    def pins(ref, numbers, names):
        actual = [observed[(ref, str(i))] for i in numbers]
        assert actual == names.split(), (ref, actual, names)

    for i in range(1, 6):
        # The remote four-pin fork has the 215 kohm EOL resistor between C and E.
        pins(f"J{i}", range(1, 5), f"A{i} K{i} GND SIG{i}")
        pins(f"Q{i}", range(1, 4), f"G{i} ISENSE K{i}")
        for k, n in enumerate(
            [
                f"V3V3 A{i}",
                f"ST{i} G{i}",
                f"G{i} GND",
                f"V3V3 SIG{i}",
                f"SIG{i} ADC{i}",
            ],
            1,
        ):
            pins(f"R{5 * (i - 1) + k}", [1, 2], n)
        pins(f"C{i}", [1, 2], f"ADC{i} GND")
    pins(
        "U1",
        [4, 5, 6, 7, 9, 21, 22, 24, 25, 36, 38],
        "ST1 ST2 ST3 ST4 ST5 MISO CS CLK MOSI V3V3 GND",
    )
    pins(
        "U2",
        range(1, 17),
        "ADC1 ADC2 ADC3 ADC4 ADC5 CURRENT GND GND GND CS MOSI MISO CLK GND V3V3 V3V3",
    )
    for ref, n in dict(
        R26="ISENSE GND",
        R27="ISENSE CURRENT",
        R28="CS V3V3",
        C6="CURRENT GND",
        C7="V3V3 GND",
        C8="V3V3 GND",
        C9="V3V3 GND",
    ).items():
        pins(ref, [1, 2], n)
    components = {p.attrib["ref"]: p for p in parts.findall("./components/comp")}
    values = {ref: part.findtext("value") for ref, part in components.items()}
    with (ROOT / "bom.csv").open() as stream:
        bom = {line["Reference"]: line for line in csv.DictReader(stream)}
    assert components.keys() == bom.keys()
    for ref, part in components.items():
        assert bom[ref]["Value"] == values[ref]
        assert bom[ref]["Manufacturer part"] == part.findtext(
            "fields/field[@name='MPN']"
        )
        assert bom[ref]["Footprint"] == part.findtext("footprint").split(":")[1]
    for i in range(5):
        assert [values[f"R{5 * i + k}"] for k in range(1, 6)] == [
            "330R",
            "100R",
            "100k",
            "100k",
            "1k",
        ]
    assert [values[f"R{i}"] for i in (26, 27, 28)] == ["27R", "1k", "10k"]
    assert all(values[f"C{i}"] == "1nF / C0G" for i in range(1, 7))
    assert values["C7"] == values["C8"] == "100nF" and values["C9"] == "4.7uF"
    return dict(
        components=len(values),
        pin_assignments=len(observed),
        signal_nets=len(set(observed.values()) - {"-"}),
    )


def export(temp):
    plot = temp / "plots"
    plot.mkdir()
    layers = (
        "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts"
    )
    run(
        "pcb",
        "export",
        "gerbers",
        "--layers",
        layers,
        "--precision",
        "6",
        "-o",
        str(plot) + "/",
        BOARD,
    )
    run(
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
        BOARD,
    )
    run(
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
        plot / "placement.csv",
        BOARD,
    )
    run("pcb", "export", "ipcd356", "-o", plot / (STEM + ".d356"), BOARD)
    assert {
        ".gtl",
        ".gbl",
        ".gts",
        ".gbs",
        ".gtp",
        ".gbp",
        ".gto",
        ".gbo",
        ".gm1",
        ".d356",
    } <= {f.suffix for f in plot.iterdir()}
    assert len(list(plot.glob("*.drl"))) == 2
    with ZipFile(FAB, "w", ZIP_DEFLATED) as z:
        for f in sorted(plot.iterdir()):
            z.write(f, f.name)
    run("sch", "export", "pdf", "-o", REVIEW / "schematic.pdf", SCH)
    run(
        "pcb",
        "export",
        "pdf",
        "--mode-multipage",
        "--layers",
        "F.Fab,B.Fab,F.Silkscreen,F.Cu,B.Cu",
        "--common-layers",
        "Edge.Cuts",
        "-o",
        temp / "layers",
        BOARD,
    )
    (REVIEW / "board-layers.pdf").write_bytes(
        (temp / "layers" / (STEM + ".pdf")).read_bytes()
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        temp = Path(work)
        for cmd, src, args in [
            ("erc", SCH, ["sch", "erc"]),
            ("drc", BOARD, ["pcb", "drc", "--all-track-errors", "--schematic-parity"]),
        ]:
            report = temp / (cmd + ".json")
            run(*args, "--exit-code-violations", "--format", "json", "-o", report, src)
            data = json.loads(report.read_text())
            if cmd == "erc":
                assert all(not sheet["violations"] for sheet in data["sheets"])
            else:
                assert all(
                    not data[k]
                    for k in ("violations", "unconnected_items", "schematic_parity")
                )
            if opts.export:
                (REVIEW / report.name).write_bytes(report.read_bytes())
        netlist = temp / "nets.xml"
        run("sch", "export", "netlist", "--format", "kicadxml", "-o", netlist, SCH)
        results = inspect_netlist(netlist)
        layout = BOARD.read_text()
        results.update(
            tracks=len(re.findall(r"\(segment\s", layout)),
            vias=len(re.findall(r"\(via\s", layout)),
            filled_ground_layers=len(
                set(re.findall(r'\(filled_polygon\s+\(layer "([FB]\.Cu)"\)', layout))
            ),
        )
        assert layout.count('(name "Objective reader ground")') == 2
        assert results["tracks"] > 0 and results["filled_ground_layers"] == 2
        if opts.export:
            export(temp)
        results.update(
            kicad=run("version"),
            erc=0,
            drc=0,
            unconnected=0,
            parity=0,
            sha256={
                p.name: sha(p)
                for p in [
                    BOARD,
                    SCH,
                    FAB,
                    ROOT / "bom.csv",
                    ROOT / "assembly.csv",
                    ROOT / "connections.csv",
                    ENDPOINT / "wiring.csv",
                    ENDPOINT / "main.py",
                ]
            },
        )
        if opts.export:
            (REVIEW / "verification.json").write_text(
                json.dumps(results, indent=2) + "\n"
            )
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
