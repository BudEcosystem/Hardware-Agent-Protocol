"""Reopen both KiCad projects, compare the actual pin nets and optionally generate fabrication files."""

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

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[2] / "hardware/actuator/pcb"))
from sexpr import loads  # noqa: E402


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def child(x, name):
    return [k for k in x if isinstance(k, list) and k[0] == name]


def col(x, name):
    return child(x, name)[0]


def prop(x, k):
    return next(p[2] for p in child(x, "property") if p[1] == k)


def mm(p):
    return tuple(float(k) for k in p)


def readnets(p):
    with p.open() as f:
        return {(r["Reference"], r["Pin"]): r["Net"] for r in csv.DictReader(f)}


def model(p):
    doc = loads(p.read_text())
    names = {n[1]: n[2].removeprefix("/") for n in child(doc, "net")}
    pads = {}
    poses = {}
    edges = []
    for f in child(doc, "footprint"):
        ref = prop(f, "Reference")
        poses[ref] = (
            f[1],
            col(f, "layer")[1],
            col(f, "at")[1:],
            [
                (a[1], col(a, "at")[1:], col(a, "size")[1:], child(a, "drill"), col(a, "layers")[1:])
                for a in child(f, "pad")
            ],
        )
        for a in child(f, "pad"):
            if not a[1]:
                continue
            net = col(a, "net")[2].removeprefix("/")
            pads[ref, a[1]] = "-" if net.startswith("unconnected-") else net
    for n in doc:
        if isinstance(n, list) and n[0].startswith("gr_") and child(n, "layer") == [["layer", "Edge.Cuts"]]:
            edges.append([c for c in n if not isinstance(c, list) or c[0] != "uuid"])
    layers = [l[1] for l in col(doc, "layers")[1:] if l[1].endswith(".Cu")]
    return dict(
        pads=pads,
        poses=poses,
        edge=edges,
        layers=layers,
        thick=float(col(col(doc, "general"), "thickness")[1]),
        tracks=len(child(doc, "segment")),
        vias=len(child(doc, "via")),
        named_nets=len(names),
    )


def run(part, stem, export):
    d = P / part
    native = d / (stem + ".kicad_pcb")
    schematic = d / (stem + ".kicad_sch")
    expected = readnets(d / "connections.csv")
    b = model(native)
    assert b["pads"] == expected and b["thick"] == 0.8
    donor = P.parent / "pod-phase"
    if part == "main":
        base = model(donor / "pod-phase.kicad_pcb")
        assert (b["layers"], b["edge"]) == (base["layers"], base["edge"])
        assert all(b["poses"][ref] == s for ref, s in base["poses"].items())
        variants = {
            "1": "V3V3",
            "18": "CL_ENG_N",
            "19": "CL_REL_N",
            "21": "CL_ENG_STB",
            "22": "CL_REL_STB",
            "30": "RTN",
        }
        assert {k: v for k, v in expected.items() if k in base["pads"] and v != base["pads"][k]} == {
            ("U1", k): v for k, v in variants.items()
        }
        assert set(b["poses"]) - set(base["poses"]) == {"J5", "R28", "R29", "R30", "R31"}
    else:
        assert b["layers"] == ["F.Cu", "B.Cu"]
        assert set(b["poses"]) == {"H1", "H2", "J1", "U1", "U2"}
        for name in ("H1", "H2"):
            assert b["poses"][name][-1][0][3][0][1] == "1.72"
        for ref, nominal in [("U1", (102.30, 105.25)), ("U2", (102.30, 102.90))]:
            assert all(abs(x - y) < 0.000002 for x, y in zip(mm(b["poses"][ref][2][:2]), nominal))
        assert len(b["edge"]) == 4
    review = d / "review"
    review.mkdir(exist_ok=True)
    archive = d / "fab/gerbers-drill.zip"

    def cli(*args):
        return subprocess.run(["kicad-cli", *map(str, args)], capture_output=True, text=True, check=True)

    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        erc = temp / "erc.json"
        drc = temp / "drc.json"
        xml = temp / "pins.xml"
        cli("sch", "erc", "--exit-code-violations", "--format", "json", "-o", erc, schematic)
        cli(
            "pcb",
            "drc",
            "--schematic-parity",
            "--all-track-errors",
            "--exit-code-violations",
            "--format",
            "json",
            "-o",
            drc,
            native,
        )
        er = json.loads(erc.read_text())
        dr = json.loads(drc.read_text())
        assert not any(s["violations"] for s in er["sheets"])
        assert not any(dr[k] for k in ("violations", "schematic_parity", "unconnected_items"))
        cli("sch", "export", "netlist", "--format", "kicadxml", "-o", xml, schematic)
        root = ET.parse(xml)
        sch = {}
        for n in root.findall("./nets/net"):
            val = n.attrib["name"].removeprefix("/")
            for pin in n.findall("node"):
                sch[pin.attrib["ref"], pin.attrib["pin"]] = "-" if val.startswith("unconnected-") else val
        assert expected == sch
        with (d / "bom.csv").open() as f:
            bom = {r["Reference"]: r for r in csv.DictReader(f)}
        population = {c.attrib["ref"]: c.findtext("value") for c in root.findall("./components/comp")}
        assert {k: r["Value"] for k, r in bom.items()} == population
        if export:
            for a in (erc, drc):
                (review / a.name).write_bytes(a.read_bytes())
            cli("sch", "export", "pdf", "-o", review / "schematic.pdf", schematic)
            f = temp / "plot"
            f.mkdir()
            layers = b["layers"] + [
                "F.Paste",
                "B.Paste",
                "F.Mask",
                "B.Mask",
                "F.Silkscreen",
                "B.Silkscreen",
                "Edge.Cuts",
            ]
            cli(
                "pcb",
                "export",
                "gerbers",
                "--layers",
                ",".join(layers),
                "--precision",
                "6",
                "-o",
                str(f) + "/",
                native,
            )
            cli(
                "pcb",
                "export",
                "drill",
                "--excellon-separate-th",
                "--excellon-units",
                "mm",
                "-o",
                str(f) + "/",
                native,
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
                f / "positions.csv",
                native,
            )
            cli("pcb", "export", "ipcd356", "-o", f / (stem + ".d356"), native)
            archive.parent.mkdir(exist_ok=True)
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
                for file in sorted(f.iterdir()):
                    z.write(file, file.name)
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None
            assert sum(x.endswith(".drl") for x in z.namelist()) == 2
            suff = {Path(x).suffix for x in z.namelist()}
            assert {".gtl", ".gbl", ".gm1", ".d356", ".csv", ".gts", ".gbs"} <= suff
            assert (".g1" in suff and ".g2" in suff) == (part == "main")
        files = [
            native,
            schematic,
            d / (stem + ".kicad_pro"),
            d / "bom.csv",
            d / "connections.csv",
            archive,
        ]
        rpt = dict(
            board=stem,
            erc_violations=0,
            drc_violations=0,
            unconnected=0,
            schematic_parity_violations=0,
            thickness_mm=b["thick"],
            layers=b["layers"],
            symbol_count=len(bom),
            pin_net_checks=len(expected),
            segments=b["tracks"],
            vias=b["vias"],
            sha256={f.name: sha(f) for f in files},
        )
        if part == "main":
            rpt["sha256"]["pod-phase.kicad_pcb"] = sha(donor / "pod-phase.kicad_pcb")
        if export:
            (review / "verification.json").write_text(json.dumps(rpt, indent=2) + "\n")
        else:
            assert rpt == json.loads((review / "verification.json").read_text())
        print(part, rpt["pin_net_checks"], "matched native pins, zero ERC/DRC, archive", sha(archive))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args()
    for group, stem in [("main", "pod-clutch"), ("head", "clutch-head")]:
        run(group, stem, args.export)
