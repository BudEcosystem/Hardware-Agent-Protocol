"""Check the selected native boards and assemble one current dry-workstation electrical release."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET
import zipfile

import pcbnew as pcb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # triAct
FORK = "EE-SX1320"


def need(condition, text):
    if not condition:
        raise ValueError(text)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_csv(path, records):
    with path.open("w", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(records)


def cli(*args):
    result = subprocess.run(
        ["kicad-cli", *map(str, args)], capture_output=True, text=True
    )
    need(
        result.returncode == 0,
        " ".join(map(str, args)) + "\n" + result.stderr + result.stdout,
    )


def clean_net(name):
    return name.removeprefix("/")


def board_pack(row, work, full):
    name = row["board"]
    src = ROOT / row["source"]
    target = work / name
    target.mkdir()
    layout = src / (name + ".kicad_pcb")
    fork = name == FORK
    sch = (HERE / "fork" if fork else src) / (name + ".kicad_sch")
    bom = sch.parent / "bom.csv"
    orig = src / ("gerber-drill.zip" if fork else "fab/gerbers-drill.zip")
    reviewed = src / "review/verification.json"
    if not fork:
        checked = json.loads(reviewed.read_text())["sha256"]
        for path in [layout, sch, orig, bom]:
            if path.name in checked:
                need(sha(path) == checked[path.name], f"{name}: hash drift {path.name}")
        need(
            all(k in checked for k in (layout.name, sch.name, orig.name)),
            name + " absent release digest",
        )
    b = pcb.LoadBoard(str(layout))
    outline = pcb.SHAPE_POLY_SET()
    need(b.GetBoardPolygonOutlines(outline), name + " outline")
    box = outline.BBox()
    dims = [box.GetWidth() / 1e6, box.GetHeight() / 1e6]
    need(
        all(
            abs(a - float(c)) < 0.001
            for a, c in zip(dims, row["dimensions_mm"].split("x"))
        ),
        name + " dimensions",
    )
    need(
        b.GetCopperLayerCount() == int(row["layers"])
        and b.GetDesignSettings().GetBoardThickness() / 1e6
        == float(row["thickness_mm"]),
        name + " stack",
    )
    qty = int(row["quantity"])
    fp = {f.GetReference(): f for f in b.GetFootprints()}
    placed = {}
    fab = target / "fabrication.zip"
    shutil.copyfile(orig, fab)
    from copper import audit

    copper_proof = audit(layout, fab)
    with zipfile.ZipFile(fab) as z:
        members = z.namelist()
        need(z.testzip() is None, name + " damaged manufacturing ZIP")
        pos = next((n for n in members if n.endswith(".csv")), None)
        if pos:
            placed = {
                r["Ref"]: r for r in csv.DictReader(io.StringIO(z.read(pos).decode()))
            }
        need(
            all(
                any(n.endswith(ext) for n in members)
                for ext in (".gbl", ".gtl", ".gts", ".gbs", ".gm1")
            )
            and any(n.endswith(".drl") for n in members),
            name + " missing fab",
        )
        for i in range(1, int(row["layers"]) - 1):
            need(
                any(n.endswith(".g" + str(i)) for n in members),
                name + " missing inner layer",
            )
        paste = {}
        for side, layer, ext in (
            ("top", pcb.F_Paste, ".gtp"),
            ("bottom", pcb.B_Paste, ".gbp"),
        ):
            count = sum(p.IsOnLayer(layer) for f in fp.values() for p in f.Pads())
            exists = any(n.endswith(ext) for n in members)
            need(not count or exists, name + " missing " + side + " paste")
            paste[side] = dict(native_pad_apertures=count, layer_in_fab=exists)
            aperture_flashes = 0
            if exists:
                image = z.read(next(n for n in members if n.endswith(ext))).decode()
                aperture_flashes = len(
                    re.findall(r"^(?:X-?\d+)?(?:Y-?\d+)?D03\*$", image, re.M)
                )
            need(
                aperture_flashes == count, name + " material paste mismatch on " + side
            )
            paste[side]["plotted_apertures"] = aperture_flashes
        mask = {}
        for ext in (".gts", ".gbs"):
            image = z.read(next(n for n in members if n.endswith(ext))).decode()
            mask[ext] = len(re.findall(r"^(?:X-?\d+)?(?:Y-?\d+)?D03\*$", image, re.M))
            need(mask[ext] > 0, name + " empty mask openings " + ext)
        drill = {
            "PTH": sum(isinstance(t, pcb.PCB_VIA) for t in b.GetTracks()),
            "NPTH": 0,
        }
        for pad in b.GetPads():
            if pad.GetDrillSize().x:
                drill[
                    "NPTH" if pad.GetAttribute() == pcb.PAD_ATTRIB_NPTH else "PTH"
                ] += 1
        for role, expected_count in drill.items():
            if fork and role == "NPTH":
                need(expected_count == 0, name + " unexpected NPTH")
                continue
            filename = name + ".drl" if fork else f"{name}-{role}.drl"
            image = z.read(filename).decode()
            reads = len(re.findall(r"^X[^\n]+", image, re.M))
            need(
                reads == expected_count, name + " physical drill count mismatch " + role
            )
    if fork:
        need(
            sum(
                1
                for f in fp.values()
                for p in f.Pads()
                if p.GetAttribute() == pcb.PAD_ATTRIB_PTH
            )
            == 4,
            "Fork plated holes",
        )
        with zipfile.ZipFile(orig) as z:
            mixed_drill_image = z.read("EE-SX1320.drl").decode()
            need(
                "TA.AperFunction,Plated,PTH" in mixed_drill_image
                and "T1C0.340" in mixed_drill_image,
                "Fork PTH declaration",
            )
    elif not {name + "-PTH.drl", name + "-NPTH.drl"} <= set(members):
        raise ValueError(name + " requires distinct plated and unplated drill files")
    with bom.open() as stream:
        parts = {
            r["Reference"]: r for r in csv.DictReader(stream) if r["Reference"] in fp
        }
    need(
        set(fp) - set(parts) == {ref for ref in fp if re.fullmatch(r"H\d+", ref)},
        name + " missing BOM reference",
    )
    coords = []
    for ref, part in sorted(
        parts.items(),
        key=lambda pair: (
            re.sub(r"\d+", "", pair[0]),
            int(re.search(r"\d+", pair[0])[0]),
        ),
    ):
        f = fp[ref]
        if "Value" in part:
            need(part["Value"] == f.GetValue(), name + " BOM value " + ref)
        if not fork and "Footprint" in part:
            need(
                part["Footprint"] == f.GetFPID().GetLibItemName(),
                name + " BOM footprint " + ref,
            )
        origin = f.GetPosition()
        x, y = origin.x / 1e6, -origin.y / 1e6
        rot = f.GetOrientationDegrees()
        side = "bottom" if f.IsFlipped() else "top"
        method = "SMT" if f.GetAttributes() & pcb.FP_SMD else "through-hole"
        if part["Manufacturer"] == "PCB fabrication":
            method = "integral copper"
        if "Sockets" in part.get("Footprint", ""):
            method = "socket then plug module"
        if fork and ref != "J1":
            pads = list(f.Pads())
            x = sum(p.GetPosition().x for p in pads) / len(pads) / 1e6
            y = -sum(p.GetPosition().y for p in pads) / len(pads) / 1e6
            rot = 90.0 if ref == "R1" else 0.0
            method = "SMT"
        if ref in placed:
            known = placed[ref]
            need(
                known["Side"] == side
                and abs(float(known["PosX"]) - x) < 0.001
                and abs(float(known["PosY"]) - y) < 0.001
                and abs((float(known["Rot"]) - rot + 180) % 360 - 180) < 0.001,
                name + " inconsistent native placement " + ref,
            )
        elif not fork and name != "hub-interface":
            need(
                method == "integral copper", name + " missing original placement " + ref
            )
        coords.append(
            dict(
                board=name,
                ref=ref,
                method=method,
                value=f.GetValue(),
                manufacturer=part["Manufacturer"],
                mpn=part["Manufacturer part"],
                footprint=part.get("Footprint", str(f.GetFPID().GetLibItemName())),
                side=side,
                x_mm=round(x, 6),
                y_mm=round(y, 6),
                rotation_deg=round(rot, 6),
                count_per_workstation=0 if method == "integral copper" else qty,
                source=part.get("Primary source", part.get("Source", "")),
            )
        )
    if fork:
        xy = {r["ref"]: (r["x_mm"], r["y_mm"], r["rotation_deg"]) for r in coords}
        need(
            xy["R1"] == (103.95, -100.0, 90.0) and xy["U1"] == (100.0, -100.0, 0.0),
            "Fork placement datum",
        )
    write_csv(target / "assembly.csv", coords)
    smt = [r for r in coords if r["method"] == "SMT"]
    if smt:
        write_csv(target / "smt-placement.csv", smt)
    if not fork:
        for filename in ("schematic.pdf", "board-layers.pdf", "assembly.svg"):
            drawing = src / "review" / filename
            if drawing.exists():
                shutil.copyfile(drawing, target / filename)
    if name == "index-brake":
        for filename in ("fit.json", "signal.json"):
            shutil.copyfile(src / "review" / filename, target / filename)
        shutil.copyfile(src / "README.md", target / "brake-notes.md")
    for filename in (
        "assembly-extras.csv",
        "field-parts.csv",
        "assembly.csv",
        "panel-parts.csv",
    ):
        source = src / filename
        if not source.exists():
            continue
        with source.open() as stream:
            supplemental = list(csv.DictReader(stream))
        # The split ninth tile and five OR1 heads are already individual release entries.
        supplemental = [
            r
            for r in supplemental
            if r.get("Use") != "AX09 branch tile external"
            and r.get("Item") != "Remote optical fork assembly"
        ]
        write_csv(target / ("field-" + filename), supplemental)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        xml = tmp / "circuit.xml"
        cli("sch", "export", "netlist", "--format", "kicadxml", "-o", xml, sch)
        netlist = ET.parse(xml)
        signal = {
            (n.get("ref"), n.get("pin")): clean_net(net.get("name"))
            for net in netlist.findall(".//nets/net")
            for n in net.findall("node")
        }
        for (ref, pin), net in signal.items():
            pads = [p for p in fp[ref].Pads() if p.GetNumber() == pin]
            need(
                pads and all(clean_net(p.GetNetname()) == net for p in pads),
                f"{name} native pin mismatch: {ref}.{pin} {net}",
            )
        if fork:
            expected = {
                (ref, str(i)): n
                for ref in ("U1", "J1")
                for i, n in enumerate(("A", "K", "E", "C"), 1)
            }
            expected.update({("R1", "1"): "C", ("R1", "2"): "E"})
            need(expected == signal, name + " distal wiring")
            need(
                expected
                == {
                    (ref, p.GetNumber()): clean_net(p.GetNetname())
                    for ref, f in fp.items()
                    for p in f.Pads()
                },
                name + " extra copper terminal",
            )
        if full or fork:
            cli("sch", "erc", "--exit-code-violations", "-o", tmp / "erc.txt", sch)
            flags = [] if fork else ["--schematic-parity"]
            cli(
                "pcb",
                "drc",
                *flags,
                "--exit-code-violations",
                "-o",
                tmp / "drc.txt",
                layout,
            )
        if fork:
            cli("sch", "export", "pdf", "-o", target / "schematic.pdf", sch)
    info = dict(
        row,
        quantity=qty,
        dimensions_mm=dims,
        layers=int(row["layers"]),
        thickness_mm=float(row["thickness_mm"]),
        pcb=layout.relative_to(ROOT).as_posix(),
        pcb_sha256=sha(layout),
        schematic=sch.relative_to(ROOT).as_posix(),
        schematic_sha256=sha(sch),
        bom=bom.relative_to(ROOT).as_posix(),
        bom_sha256=sha(bom),
        fabrication_source=orig.relative_to(ROOT).as_posix(),
        original_fabrication_sha256=sha(orig),
        fabrication_sha256=sha(fab),
        native_pins_checked=len(signal),
        copper=copper_proof,
        placements=sum(r["method"] != "integral copper" for r in coords),
        paste=paste,
        mask_opening_flashes=mask,
        native_and_plotted_drill_counts=drill,
        placement_sha256=sha(target / "assembly.csv"),
        fabrication_files=members,
        revision=netlist.findtext("design/sheet/title_block/rev")
        or sch.read_text().split('(rev "')[1].split('"')[0],
    )
    return info, coords


def build(destination, full, *, clutch=False):
    destination.mkdir(exist_ok=True, parents=True)
    version = subprocess.check_output(["kicad-cli", "version"], text=True).strip()
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        manifest = []
        combined = []
        with (HERE / "release.csv").open() as stream:
            boards = list(csv.DictReader(stream))
        if clutch:
            with (HERE / "clutch-boards.csv").open() as stream:
                replacement = list(csv.DictReader(stream))
            boards = [r for r in boards if r["board"] != "pod-phase"] + replacement
        for row in boards:
            desc, rows = board_pack(row, work, full)
            manifest.append(desc)
            combined.extend(rows)
        manifest_path = work / "manifest.json"
        manifest_path.write_text(
            json.dumps(
                dict(
                    schema="triact.electrical-build/1",
                    native_erc_drc_all=full,
                    electrical_terminal_parity_all=True,
                    kicad=version,
                    board_types=len(manifest),
                    installed_pcbs=sum(b["quantity"] for b in manifest),
                    boards=manifest,
                ),
                indent=2,
            )
            + "\n"
        )
        write_csv(work / "assembly-all.csv", combined)
        items = {}
        for row in combined:
            if not row["count_per_workstation"]:
                continue
            key = (row["manufacturer"], row["mpn"])
            if key not in items:
                items[key] = dict(
                    manufacturer=key[0],
                    mpn=key[1],
                    quantity=0,
                    assignments=[],
                    source=row["source"],
                )
            item = items[key]
            item["quantity"] += row["count_per_workstation"]
            item["assignments"].append(row["board"] + "/" + row["ref"])
        for item in items.values():
            item["assignments"] = " ".join(item["assignments"])
        write_csv(work / "procurement.csv", [items[key] for key in sorted(items)])

        shutil.copyfile(HERE / ("CLUTCH-BUILD.md" if clutch else "README.md"), work / "README.md")
        for p in sorted((HERE / "fork").glob("*.kicad_*")):
            shutil.copyfile(p, work / FORK / p.name)
        shutil.copyfile(HERE / "fork/sym-lib-table", work / FORK / "sym-lib-table")
        shutil.copyfile(HERE / "fork/bom.csv", work / FORK / "bom.csv")
        for p in (HERE / "external.csv",):
            shutil.copyfile(p, work / p.name)
        if clutch:
            # Match the flash image to the exact Rev D board checked by the
            # firmware pin verifier before including it in a fabrication pack.
            pin_report = ROOT / "firmware/stm32/review/TriAct-G031K8-clutch.json"
            binary = ROOT / "firmware/stm32/review/TriAct-G031K8-clutch.bin"
            pins = json.loads(pin_report.read_text())
            need(sha(binary) == pins["bin_sha256"], "clutch image differs from the pin report")
            revised = next(b for b in manifest if b["board"] == "pod-clutch")
            need(revised["pcb"] == pins["board_source"] and revised["pcb_sha256"] == pins["netlist_sha256"],
                 "clutch board differs from the pin report")
            shutil.copyfile(pin_report,work/"pod-clutch"/pin_report.name)
            shutil.copyfile(binary,work/"pod-clutch"/binary.name)
            shutil.copyfile(HERE / "clutch-boards.csv", work / "clutch-boards.csv")
            pickup = ROOT / "electronics/clutch-reader"
            for subdir, board in (("head", "clutch-head"), ("main", "pod-clutch")):
                shutil.copyfile(pickup / subdir / "connections.csv", work / board / "connections.csv")
            for path in (pickup / "README.md", pickup / "pickup.cir", pickup / "review/electrical.json",
                         pickup / "review/geometry.json"):
                shutil.copyfile(path, work / "clutch-head" / path.name)
            mechanical = ROOT / "design/clutch-reader"
            shop = work / "pickup-mechanics"
            shop.mkdir()
            revision = json.loads((mechanical / "revision-b/review/release.json").read_text())
            for name in ("cad/CR01B.step", "cad/CR01B-finish-and-gauges.pdf"):
                part = mechanical / "revision-b" / name
                need(sha(part) == revision["file_sha256"][name], "matched fork differs from its release")
                shutil.copyfile(part, shop / part.name)
            for name in ("cad/CR02.step", "cad/E03-reader-drill.dxf", "cad/Clutch-reader-first-article.pdf",
                         "cad/wire-controls.json", "revision-b/README.md"):
                part = mechanical / name
                shutil.copyfile(part, shop / part.name)
            with (work / "external.csv").open("a", newline="") as stream:
                writer = csv.writer(stream,lineterminator="\n")
                writer.writerow(["Internal reader leads",45,"Five per cartridge",
                    "Five individually formed wires from J5 to the fixed head; check terminal orientation and bend radius.",
                    "pickup-mechanics/wire-controls.json"])
                writer.writerow(["Clutch fork and two-screw reader holder",9,"One set per cartridge",
                    "Net replacement set; machine the variant fork, fit the holder and inspect the deck holes and axial clearances.",
                    "pickup-mechanics/CR01B-finish-and-gauges.pdf"])
        with zipfile.ZipFile(
            destination / ("clutch-electrical.zip" if clutch else "dry-electrical.zip"), "w", compression=zipfile.ZIP_DEFLATED
        ) as z:
            for f in sorted(work.rglob("*")):
                if f.is_file():
                    entry = zipfile.ZipInfo(
                        f.relative_to(work).as_posix(), (2026, 1, 1, 0, 0, 0)
                    )
                    z.writestr(
                        entry, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED
                    )
        shutil.copyfile(manifest_path, destination / "manifest.json")
        for filename in ("assembly-all.csv", "procurement.csv"):
            shutil.copyfile(work / filename, destination / filename)
        print(
            f"{len(manifest)} board types, {sum(b['quantity'] for b in manifest)} installed PCBs; {sum(r['count_per_workstation'] for r in combined)} board component/module placements"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--clutch", action="store_true", help="Build the nine Rev D cartridges and nine clutch heads on the same dry workstation.")
    parser.add_argument(
        "--full",
        action="store_true",
        help="Also rerun native ERC and DRC/schematic parity for all projects. The five fork heads have explicit native net-to-pad parity.",
    )
    args = parser.parse_args()
    destination = args.output or HERE / ("clutch-review" if args.clutch else "review")
    build(destination.resolve(), args.full, clutch=args.clutch)
