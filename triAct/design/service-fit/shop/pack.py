"""Collect only the active nine-drive geometry, then independently reopen the shop archive."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from io import StringIO
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import cadquery as cq

HERE = Path(__file__).resolve().parent
FIT = HERE.parent
DESIGN = FIT.parent
SPINDLE = DESIGN / "service-spindle"
GEARS = DESIGN / "service-gears/review"
REPO = DESIGN.parent.parent


def digest(content):
    return hashlib.sha256(content).hexdigest()


def json_bytes(payload):
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()


def pack(native, output):
    files = {}
    origin = {}

    def add(name, path, source=None):
        assert name not in files, name
        files[name] = path.read_bytes()
        origin[name] = source or str(path.relative_to(REPO))

    def generated(name, payload, source):
        assert name not in files, name
        files[name] = json_bytes(payload)
        origin[name] = source

    add("START-HERE.md", HERE / "order.md")
    add("parts.csv", HERE / "parts.csv")
    add("electrical-reference.md", HERE / "electrical-reference.md")
    add("Drawings/F01-F03-Fit-revision.pdf", FIT / "review/Fit-revision-drawings.pdf")
    add(
        "Drawings/S01-S04-Foundation.pdf",
        SPINDLE / "review/Spindle-and-support-drawings.pdf",
    )
    add("Drawings/Gear-pair.pdf", GEARS / "gear-drawings.pdf")
    add(
        "Drawings/Motor-deck-machining.dxf", SPINDLE / "review/Motor-deck-machining.dxf"
    )
    add("Drawings/Drive-and-service.png", FIT / "review/Low-play-service-views.png")
    for n in (17, 45):
        add(f"Drawings/{n}T-profile.dxf", GEARS / f"{n}T-profile.dxf")

    revised = json.loads((FIT / "review/cad.json").read_text())
    steps = {}
    for file, expected in revised["step"].items():
        p = FIT / "cad" / file
        assert digest(p.read_bytes()) == expected, file
        steps[p] = 45 if file == "Low-play transmission.step" else 1
    for stem, props in revised["part_map"].items():
        if props["changed"] or stem.endswith(" 2"):
            continue
        src = SPINDLE / "cad" / (stem + ".step")
        if src.is_file():
            steps[src] = 1
    for k in ("17T-pinion.step", "45T-idler.step", "DIN84-M1.2x4.step"):
        steps[GEARS / k] = 1
    for k in ("GO receiver plug.step", "NO-GO receiver plug.step"):
        steps[FIT / "tooling" / k] = 1
    for k in ("short-fork.step", "nutplate.step"):
        steps[DESIGN / "remote-linkage/condenser/cad" / k] = 1
    assert len(steps) == 22, list(steps)

    reopened = {}
    for p, count in steps.items():
        a = cq.importers.importStep(str(p)).val()
        solids = a.Solids()
        assert len(solids) == count, (p, len(solids))
        assert all(s.isValid() and s.Volume() > 0 for s in solids), p
        target = "Transmission" if count == 45 else "Metal"
        if p.parent.name == "tooling":
            target = "Shared-gauges"
        if "condenser" in p.parts:
            target = "AX09-existing-fixture"
        key = f"{target}/{p.name}"
        bb = a.BoundingBox()
        reopened[key] = dict(
            valid=True,
            solids=count,
            bbox_mm=[round(v, 4) for v in (bb.xlen, bb.ylen, bb.zlen)],
            sha256=digest(p.read_bytes()),
        )
        add(key, p)
    generated(
        "Evidence/step-reopen.json",
        reopened,
        "CadQuery/OCP importStep, valid and positive-volume solids",
    )
    source = DESIGN / "distal-reader/review/Distal-reader-workstation.blend"
    index = json.loads((native / "native-index.json").read_text())
    checks = json.loads((native / "print-check.json").read_text())
    assert index["source_sha256"] == digest(source.read_bytes()) == checks["source"]
    assert Counter(v["receiver"] for v in index["stations"].values()) == {
        "small": 7,
        "fine": 1,
        "coarse": 1,
    }
    assert set(checks["parts"]) == set(index["parts"]) and len(index["parts"]) == 29
    for k, part in checks["parts"].items():
        isprint = part["use"] == "fit print"
        p = native / (k + ".stl")
        assert (
            part["sha256"] == digest(p.read_bytes())
            and part["manifold"]
            and part["bodies"] == 1
        )
        assert not isprint or part["layers"] > 0
        add(
            f"{'Fit-prints' if isprint else 'Pattern-references'}/{p.name}",
            p,
            f"{source.relative_to(REPO)} :: {index['parts'][k]['source_object']}",
        )
    for f in ("native-index.json", "print-check.json", "joints.json"):
        add(
            "Evidence/" + f,
            native / f,
            "shop export_native.py / check_prints.py / assembly_check.py",
        )
    for f in ("fit-limits.json", "three-cups.json"):
        add("Evidence/" + f, FIT / "review" / f)
    add("Evidence/active-transmission-map.json", FIT / "review/cad.json")

    # Also identify the external PCB and fab payload without duplicating a PCB kit.
    electrical = DESIGN.parent / "electronics/pod-internal"
    external = {
        str(p.relative_to(REPO)): digest(p.read_bytes())
        for p in (
            source,
            FIT / "review/Low-play-cartridge.blend",
            electrical / "pod-internal.kicad_pcb",
            electrical / "pod-internal.kicad_sch",
            electrical / "bom.csv",
            electrical / "fab/gerbers-drill.zip",
        )
    }
    manifest = {
        "length_unit": "mm",
        "external_source_sha256": external,
        "members": {
            name: {"sha256": digest(blob), "origin": origin[name]}
            for name, blob in sorted(files.items())
        },
    }
    generated(
        "Evidence/provenance.json", manifest, "self-excluding member digest table"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.name + ".tmp")
    with ZipFile(tmp, "w") as z:
        for name, blob in sorted(files.items()):
            info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            z.writestr(info, blob, compress_type=ZIP_DEFLATED, compresslevel=6)
    with ZipFile(tmp) as z:
        assert z.testzip() is None and set(z.namelist()) == set(files)
        for name, desc in manifest["members"].items():
            assert digest(z.read(name)) == desc["sha256"]
        for url in re.findall(
            r"\[[^\]]+\]\(([^)]+)\)", z.read("START-HERE.md").decode()
        ):
            if not url.startswith("https://"):
                assert unquote(url) in z.namelist(), url
        bom = list(csv.DictReader(StringIO(z.read("parts.csv").decode())))
        assert len({r["id"] for r in bom}) == len(bom)
        assert all(r["nine_installed"] and r["operation"] for r in bom)
    tmp.replace(output)
    print(
        json.dumps(
            {
                "archive": str(output),
                "sha256": digest(output.read_bytes()),
                "bytes": output.stat().st_size,
                "members": len(files),
                "order_lines": len(bom),
                "STEP": len(steps),
                "fit_prints": sum(
                    p["use"] == "fit print" for p in checks["parts"].values()
                ),
                "pattern_references": sum(
                    p["use"] == "reference only" for p in checks["parts"].values()
                ),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("native", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    pack(args.native, args.archive)
