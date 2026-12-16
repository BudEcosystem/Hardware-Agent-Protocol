"""Reopen the index brake reader, trace fitted loader pins and release one assembly."""

from pathlib import Path
import argparse, csv, hashlib, json, subprocess, sys, tempfile, zipfile
from xml.etree import ElementTree as ET
import pcbnew as k

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
sys.path.insert(0, str(BASE.parent / "dry-build"))
from copper import audit


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cli(*args):
    subprocess.run(["kicad-cli", *map(str, args)], capture_output=True, check=True)


def main(export):
    name = "index-brake"
    p = BASE / (name + ".kicad_pcb")
    sch = BASE / (name + ".kicad_sch")
    b = k.LoadBoard(str(p))
    ds = BASE / "review"
    board_sha = sha(p)
    parts = {}
    holes = []
    fp = {f.GetReference(): f for f in b.GetFootprints()}
    for ref, f in fp.items():
        v = f.GetPosition()
        xy = [v.x / 1e6 - 100, v.y / 1e6 - 100]
        if ref.startswith("H"):
            holes.append(xy)
            assert list(f.Pads())[0].GetDrillSize().x == k.FromMM(2.3)
        else:
            parts[ref] = {"local_xy": xy, "bottom": f.IsFlipped()}
    assert (
        b.GetDesignSettings().GetBoardThickness() == k.FromMM(1.0)
        and b.GetCopperLayerCount() == 2
    )
    expected = {
        (r["Reference"], r["Pin"]): r["Net"]
        for r in csv.DictReader((BASE / "connections.csv").open())
    }
    reference = ROOT / "loader/electronics/connections.csv"
    host = {
        (r["Reference"], r["Pin"]): r["Net"] for r in csv.DictReader(reference.open())
    }
    assert [
        (expected["J1", str(i)], host[ref, pin])
        for i, (ref, pin) in enumerate(
            (("J6", "1"), ("J6", "2"), ("J6", "8"), ("J7", "7")), 1
        )
    ] == [(x, x) for x in ("V3", "HRET", "Z_LOCK", "Z_FREE")]
    assert [host["U5", n] for n in ["9", "17"]] == ["Z_LOCK", "Z_FREE"]
    assert [host["RN6", "2"], host["RN6", "7"], host["RN8", "1"], host["RN8", "8"]] == [
        "Z_LOCK",
        "HRET",
        "Z_FREE",
        "HRET",
    ]
    for q, xy in (("Q1", [8, 21.9]), ("Q2", [8, 6.7])):
        assert (
            max(abs(a - c) for a, c in zip(parts[q]["local_xy"], xy)) < 1e-5
            and parts[q]["bottom"]
        )
        pads = {t.GetNumber(): t for t in fp[q].Pads()}
        a = pads["1"].GetPosition()
        c = pads["4"].GetPosition()
        assert a.x == c.x and abs(a.y - c.y) == k.FromMM(
            5.1
        )  # through-slot light travels along world Y
    with tempfile.TemporaryDirectory() as temp:
        t = Path(temp)
        plot = t / "plots"
        plot.mkdir()
        cli(
            "sch",
            "erc",
            "--exit-code-violations",
            "--format",
            "json",
            "-o",
            t / "erc.json",
            sch,
        )
        cli(
            "pcb",
            "drc",
            "--all-track-errors",
            "--schematic-parity",
            "--exit-code-violations",
            "--format",
            "json",
            "-o",
            t / "drc.json",
            p,
        )
        cli(
            "sch", "export", "netlist", "--format", "kicadxml", "-o", t / "sch.xml", sch
        )
        nodes = {
            (n.get("ref"), n.get("pin")): net.get("name").lstrip("/")
            for net in ET.parse(t / "sch.xml").findall(".//nets/net")
            for n in net.findall("node")
        }
        assert (
            expected
            == nodes
            == {
                (ref, pad.GetNumber()): pad.GetNetname().lstrip("/")
                for ref, f in fp.items()
                for pad in f.Pads()
                if pad.GetNumber()
            }
        )
        if export:
            cli(
                "pcb",
                "export",
                "gerbers",
                "--layers",
                "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts",
                "--precision",
                "6",
                "-o",
                str(plot) + "/",
                p,
            )
            cli(
                "pcb",
                "export",
                "drill",
                "--excellon-separate-th",
                "-o",
                str(plot) + "/",
                p,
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
                plot / (name + "-positions.csv"),
                p,
            )
            cli("pcb", "export", "ipcd356", "-o", plot / (name + ".d356"), p)
            with zipfile.ZipFile(t / "fab.zip", "w", zipfile.ZIP_DEFLATED) as z:
                for file in sorted(plot.iterdir()):
                    z.write(file, file.name)
            proof = audit(p, t / "fab.zip")
            (BASE / "fab/gerbers-drill.zip").write_bytes((t / "fab.zip").read_bytes())
            for fn in ("drc.json", "erc.json"):
                (ds / fn).write_bytes((t / fn).read_bytes())
            cli("sch", "export", "pdf", "-o", ds / "schematic.pdf", sch)
            cli(
                "pcb",
                "export",
                "pdf",
                "--mode-multipage",
                "--layers",
                "F.Fab,F.Cu,B.Cu,B.Fab",
                "--common-layers",
                "Edge.Cuts",
                "-o",
                str(t / "pdf") + "/",
                p,
            )
            (ds / "board-layers.pdf").write_bytes(
                (t / "pdf" / (name + ".pdf")).read_bytes()
            )
        else:
            proof = audit(p, BASE / "fab/gerbers-drill.zip")
    board = dict(parts=parts, mounts_xy=holes, pcb_sha256=board_sha)
    checked = dict(
        kicad_version=k.Version(),
        erc=0,
        drc=0,
        unconnected=0,
        parity=0,
        verified_pin_count=len(nodes),
        copper=proof,
        host_io_sha256=sha(reference),
        sha256={
            f.name: sha(f)
            for f in (
                p,
                sch,
                BASE / "bom.csv",
                BASE / "connections.csv",
                BASE / "fab/gerbers-drill.zip",
            )
        },
    )
    if export:
        (ds / "board.json").write_text(json.dumps(board, indent=2) + "\n")
        (ds / "verification.json").write_text(json.dumps(checked, indent=2) + "\n")
    print(json.dumps(checked))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    main(parser.parse_args().export)
