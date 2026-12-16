"""Resolve the HELU four-joint build sources into quantities and STEP occurrence assignments."""

from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

M = Path(__file__).resolve().parent
BASE = M / "generated/post-mount"
CLAMP = BASE / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
CAB = CLAMP / "cable-spans/root/cabinet"
GUIDE = CAB / "guided"
ARM = GUIDE / "roboflex-25469"
OUT = ARM / "installed-hardware"

# Each pattern is matched against an entire STEP occurrence name.
STRUCTURE = {
    "CHD-20-100": r"\d+-joint-CHD-(?:housing|rotor)-envelope",
    "Rear plate": r"\d+-joint-rear-plate",
    "Post": r"\d+-joint-post-\d",
    "Rear M6 screw": r"\d+-joint-rear-screw-\d",
    "Rear washer": r"\d+-joint-rear-washer-\d",
    "Clock pin": r"\d+-joint-joint-key",
    "Stator carrier": r"\d+-joint-stator-carrier",
    "Rotor adapter": r"\d+-joint-rotor-adapter",
    "Stator screw": r"\d+-joint-stator-screw-\d",
    "Rotor screw": r"\d+-joint-rotor-screw-\d",
    "Straight link": r"\d+-link-link",
    "Right angle elbow": r"\d+-elbow-elbow",
    "Passive clock pin": r"\d+-(?:elbow|link)-key",
    "Seam screw": r"seam-\d+-\d-screw",
    "Seam washer": r"seam-\d+-\d-washer",
    "Pickup socket": "Terminal socket",
    "Power clamp bridge": r"clamp-\d+-bridge",
    "Power clamp post-cap": r"clamp-\d+-post-cap-\d",
    "Power clamp jacket-cap": r"(?:clamp-\d+|feedthrough)-jacket-cap",
    "Power clamp M4x25": r"clamp-\d+-post-screw-\d--?1",
    "Power clamp M4x16": r"(?:clamp-\d+|feedthrough)-cover-screw--?1",
}
GUIDE_PARTS = {
    "Frame bracket": "bend-support-bracket",
    "M4 x 55 tie screw": r"bend-support-tie-\d",
    "M4 washer": r"bend-support-washer-\d",
    "M4 nut": r"bend-support-nut-\d",
}
HELU_PARTS = {
    "Four-channel half liner": r"(?:clamp-\d+|feedthrough)-(?:inner|outer)-liner",
    "Guide end cheek": "bend-support-slice-0",
    "Guide spacer": r"bend-support-slice-[123]",
    "Guide opposite cheek": "bend-support-slice-4",
}
TERMINALS = {
    "Feed-through block": r"tray-PT-2_5-envelope-\d",
    "End plate": "tray-end-cover-envelope",
    "End stop": "tray-end-stop-envelope-(?:left|right)",
    "Drive-side ferrule": r"tray-(?:insulated-collar|crimp-envelope)-\d",
    "DIN rail": "tray-DIN-rail",
    "Backplate": "tray-mounting-plate",
}
ROOT = {
    "Root foot": "scalloped-foot",
    "Support plate": "support-plate",
    "Base locating key": "Base clock pin",
    "Root-to-foot screw and washer": "Base seam (?:screw|washer) [1-4]",
    "Support-to-foot screw and washer": "Plate (?:anchor|washer) [1-4]",
}


def mount(name):
    if match := re.fullmatch(r"(\d+)-(joint|elbow|link)-(.+)", name):
        i = int(match[1])
        moving = match[3].startswith(("rotor-", "CHD-rotor")) or match[3] == "joint-key"
        return i, moving
    if match := re.match(r"seam-(\d+)-", name):
        return int(match[1]) + 1, False
    if match := re.match(r"clamp-(\d+)-", name):
        return int(match[1]) + 1, False
    if name == "Terminal socket" or name.startswith("Pickup M6x12"):
        return 11, True
    return None, False


def read(path):
    with path.open(newline="") as f:
        return list(csv.reader(f))[1:]


def source(path, item):
    return str(path.relative_to(M)) + " # " + item


def write_csv(path, fields, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def build():
    audit = json.loads((OUT / "assembly-audit.json").read_bytes())
    step = OUT / "installed-arm.step"
    if sha256(step.read_bytes()).hexdigest() != audit["installed_sha256"]:
        raise ValueError("STEP changed after geometric inspection")
    names = set(audit["solid_counts"])
    if len(names) != 375 or set(audit["solid_counts"].values()) != {1}:
        raise ValueError("expected single-solid occurrences")
    lines = []
    assigned = {}

    def add(group, item, qty, unit, spec, src, pattern=None, *, members=1, detail=""):
        found = sorted(n for n in names if pattern and re.fullmatch(pattern, n))
        if pattern and len(found) != int(qty) * members:
            raise ValueError(
                f"{item}: {len(found)} solids for quantity {qty} x {members}"
            )
        for n in found:
            if n in assigned:
                raise ValueError(f"Duplicate BOM owner for {n}")
            assigned[n] = item
        lines.append(
            dict(
                section=group,
                item=item,
                quantity=qty,
                unit=unit,
                specification=spec,
                STEP_solids=len(found),
                selection_or_scope=detail,
                source=src,
            )
        )

    path = CLAMP / "configured-arm-bom.csv"
    rows = read(path)
    panel_path = CAB / "feedthrough-bom.csv"
    panel = {row[0]: row for row in read(panel_path)}
    assert {r[0] for r in rows} == STRUCTURE.keys() | {"Power clamp liner"}
    for item, qty, spec in rows:
        if item == "Power clamp liner":
            continue
        qty = int(qty)
        src = source(path, item)
        reuse = {
            "Power clamp jacket-cap": "jacket cap",
            "Power clamp M4x16": "M4 × 16",
        }.get(item)
        if reuse:
            qty += int(panel[reuse][1])
            src += "; " + source(panel_path, reuse)
        if item == "CHD-20-100":
            spec = "nMotion NA-CHD-20-100. Housing and rotor together form one purchased drive."
        if item == "Seam screw":
            spec = "M6 × 20 flanged button head, ISO 7380-2. Inspect reduced loadability, seating and preload."
        add(
            "Arm and repeated clamp hardware",
            item,
            qty,
            "each",
            spec,
            src,
            STRUCTURE[item],
            members=2 if item == "CHD-20-100" else 1,
        )

    path = BASE / "chd-20/foundation/installation-bom.csv"
    for item, qty, spec in read(path):
        pair = item.endswith("screw and washer")
        add(
            "Foundation",
            item,
            qty,
            "set" if pair or item == "Frame fastener set" else "each",
            spec,
            source(path, item),
            ROOT.get(item),
            members=2 if pair else 1,
            detail="Select against surveyed bench." if item not in ROOT else "",
        )
    toolpath = M / "workcell/direct_access/bom.csv"
    tool = next(r for r in read(toolpath) if r[0] == "Pickup fastening screws")
    add(
        "Tool",
        tool[0],
        tool[1],
        "each",
        "M6 × 12 socket head. Nominal full head Ø10 × 6, 5 mm hex. Inspect 8.5 mm nominal penetration and available full threads.",
        source(toolpath, tool[0]),
        r"Pickup M6x12 [1-4]",
    )
    for item, tag in [
        ("panel sample", "panel"),
        ("split carrier", "carrier"),
        ("M4 × 10", "panel-screw--?1"),
    ]:
        _, qty, spec = panel[item]
        add(
            "Panel entry",
            item,
            qty,
            "each",
            spec,
            source(panel_path, item),
            "feedthrough-" + tag,
        )
    path = GUIDE / "support-bom.csv"
    for item, qty, spec in read(path):
        if item in {"Negative Y end cheek", "Positive Y end cheek", "Inner spacer"}:
            continue
        pattern = GUIDE_PARTS.get(item)
        if not pattern and item != "Frame anchor position":
            raise ValueError(item)
        add(
            "Bend guide",
            item,
            qty,
            "position" if pattern is None else "each",
            spec,
            source(path, item),
            pattern,
        )
    path = ARM / "bom.csv"
    helu = {r[0]: r for r in read(path)}
    for item, pattern in HELU_PARTS.items():
        _, qty, spec, detail = helu[item]
        add(
            "Revised cable hardware",
            item,
            qty,
            "each",
            spec,
            source(path, item),
            pattern,
            detail=detail,
        )
    path = GUIDE / "cabinet-terminals/bom.csv"
    for item, qty, spec, detail in read(path):
        unit = "set" if item.endswith(" set") else "each"
        add(
            "Terminal tray",
            item,
            qty,
            unit,
            spec,
            source(path, item),
            TERMINALS.get(item),
            members=2 if item == "Drive-side ferrule" else 1,
            detail=detail,
        )
    cuts = GUIDE / "branch-allocations.csv"
    stock = Decimal(helu["DC cable"][1].split()[0])
    with cuts.open(newline="") as f:
        branch = {
            r["branch"]: Decimal(r["total_one_way_mm"]) / 1000
            for r in csv.DictReader(f)
        }
    assert set(branch) == {"J1", "J2", "J3", "J4"} and abs(
        sum(branch.values()) - stock
    ) < Decimal("0.000005")
    # The surfaces along a branch are multiple portions of the same purchased cable.
    cable = "DC cable"
    occ = []
    for i, length in sorted(branch.items()):
        k = int(i[1:])
        bits = [
            f"feed-{k}",
            f"tray-jacket-{i}",
            f"tray-core-{2 * k - 1}",
            f"tray-core-{2 * k}",
        ]
        if k >= 2:
            bits.append(f"root-{k}")
        if k >= 3:
            bits.append(f"middle-{k}")
        if k == 4:
            bits.append("wrist")
        assert all(n in names and n not in assigned for n in bits)
        for n in bits:
            assigned[n] = cable
        occ.append(
            dict(
                branch=i,
                allocation_mm=float(length * 1000),
                STEP_occurrences=" | ".join(bits),
            )
        )
    add(
        "Power harness",
        cable,
        str(stock),
        "m",
        helu[cable][2],
        source(ARM / "bom.csv", cable),
        detail="Four continuous two-core branches. Procurement scrap and service changes additional. See branch-cuts.csv.",
    )
    lines[-1]["STEP_solids"] = sum(len(r["STEP_occurrences"].split(" | ")) for r in occ)

    nlink = BASE / "chd-20/metrology/nmotion-host/installation-bom.csv"
    for item, spec, _, qty, _, detail in read(nlink):
        if item == "Actuator power branch":
            item = "Drive power mating and branch protection"
            spec = "One protected branch termination per drive; HELU cable and tray terminations are already quantified."
        add(
            "CHD control and power",
            item,
            qty,
            "interface"
            if item
            in {
                "Joint data connection",
                "Drive power mating and branch protection",
                "CAN end termination",
            }
            else "each",
            spec,
            source(
                nlink,
                "Actuator power branch"
                if item.startswith("Drive power mating")
                else item,
            ),
            detail=detail,
        )
    pcb = M / "workcell/electronics/reader-panel.kicad_pcb"
    path = pcb.parent / "bom.csv"
    add(
        "Microscope reader",
        "Reader PCB",
        1,
        "board",
        "100 × 40 mm bare board. Use the native board and fabrication set.",
        str(pcb.relative_to(M)),
    )
    refs = {}
    for fp, ref in re.findall(
        r'\(footprint "([^"]+)".*?\(property "Reference" "([^"]+)"',
        pcb.read_text(),
        re.S,
    ):
        if ref in refs:
            raise ValueError("Duplicate PCB reference")
        refs[ref] = fp
    headers = read(path)
    assert set(refs) == {r[0] for r in headers}
    for mpn, count in Counter(r[2] for r in headers).items():
        selected = [r[0] for r in headers if r[2] == mpn]
        family = "JST_PH" if "PH-K" in mpn else "JST_XH"
        assert all(family in refs[k] for k in selected)
        add(
            "Microscope reader",
            mpn,
            count,
            "each",
            "JST six-position header at " + ", ".join(selected),
            source(path, ",".join(selected)),
        )
    add(
        "Installation reference",
        "Camera stand envelope",
        1,
        "reference",
        "35 mm stand clearance obstacle at the modeled installation.",
        source(step, "stand"),
        "stand",
        detail="Survey existing equipment. Exclude from purchasing.",
    )
    if names != set(assigned):
        raise ValueError(f"Unassigned CAD occurrences: {sorted(names - set(assigned))}")
    if len({r["item"] for r in lines}) != len(lines):
        raise ValueError("Repeated BOM item")
    write_csv(OUT / "installed-bom.csv", lines[0].keys(), lines)
    write_csv(OUT / "branch-cuts.csv", occ[0].keys(), occ)
    write_csv(
        OUT / "cad-crosswalk.csv",
        ["STEP_occurrence", "item"],
        [dict(STEP_occurrence=k, item=v) for k, v in sorted(assigned.items())],
    )
    return lines


if __name__ == "__main__":
    build()
