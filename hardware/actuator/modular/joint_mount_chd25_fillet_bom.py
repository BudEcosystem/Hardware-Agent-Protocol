"""Reconcile the 481-solid fitted arm with its electrical and microscope build items."""

import csv
from hashlib import sha256
import json
import re
from joint_mount_chd25_fillet_fit import OUT, DEST
from joint_mount_chd_installed_bom import STRUCTURE, ROOT, M
from joint_mount_chd_installed_fasteners import parts
from joint_mount_chd25_power_drawing import table


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def run():
    stock = OUT / "installed-selection-fit.step"
    report = json.loads((OUT / "installed-selection-cad.json").read_bytes())
    assert report["step_sha256"] == sha256(stock.read_bytes()).hexdigest()
    occurrences = parts(stock)
    assert len(occurrences) == 481 and all(
        len(s.Solids()) == 1 for s, _ in occurrences.values()
    )
    electrical = OUT.parents[2] / "electrical-build"
    lines = []
    assigned = {}

    def add(section, item, qty, unit, spec, status, pattern=None, count=None):
        line = len(lines) + 1
        names = sorted(n for n in occurrences if pattern and re.fullmatch(pattern, n))
        if count is not None:
            assert len(names) == count, (item, names, count)
        for n in names:
            assert n not in assigned
            assigned[n] = (line, section, item)
        lines.append([line, section, item, qty, unit, spec, status, len(names)])

    patterns = {
        **STRUCTURE,
        **ROOT,
        "CHD-25-100": STRUCTURE["CHD-20-100"],
        "Root foot": "Scalloped foot",
        "Support plate": "Support plate",
        "Pickup attachment screws": r"Pickup M6x12 [1-4]",
    }
    for r in read(DEST.parent / "pickup/six-axis-pickup-bom.csv"):
        item = r["item"]
        qty = int(r["quantity"])
        solid = r["in mounted STEP"] == "yes"
        mult = (
            2
            if item
            in (
                "CHD-25-100",
                "Root-to-foot screw and washer",
                "Support-to-foot screw and washer",
            )
            else 1
        )
        add(
            r["assembly"],
            item,
            qty,
            r["unit"],
            r["specification or selection"],
            "Modeled" if solid else "Site selection",
            patterns.get(item),
            qty * mult if solid else 0,
        )
    guide = OUT.parents[2] / "positioning/station-guide/bom.csv"
    prefix = r"(?:focus|light|stage_x|stage_y)-"
    guide_patterns = {
        "Guide yoke": "yoke",
        "Bronze liner": "liner",
        "Station post rework": "post",
        "Guide mounting screw": r"screw-[1-4]",
        "Round dowel": "round-dowel",
        "Diamond dowel": "diamond-dowel",
    }
    for r in read(guide):
        if r["Part"] in guide_patterns:
            qty = int(r["Four stations"])
            add(
                "indexed stations",
                r["Part"],
                qty,
                "each",
                r["Material or specification"] + ". " + r["First-article condition"],
                "Modeled",
                prefix + guide_patterns[r["Part"]],
                qty,
            )
    station_parts = {
        "Double-D input arbor": "arbor",
        "Plain bush": "(?:front|rear)-bush",
        "Axial stop collar": "shaft-collar",
    }
    for r in read(M / "workcell/direct_access/bom.csv"):
        item = r["Item"]
        if item in station_parts:
            qty = int(r["Quantity"])
            add(
                "indexed stations",
                item,
                qty,
                "each",
                r["Material or interface"],
                "Modeled; qualify at indexed installation",
                prefix + station_parts[item],
                qty,
            )
        if item in (
            "Foot fasteners",
            "Bidirectional transmission",
            "Torque limiter",
            "Dial caps and liners",
        ):
            add(
                "station integration",
                item,
                r["Quantity"],
                "as stated",
                r["Material or interface"],
                "Fit and select for the overhead station and microscope",
            )
    hardware = {
        "bridge": "bridge",
        "post-cap": "post-cap-[12]",
        "jacket-cap": "jacket-cap",
        "liner": "(?:inner|outer)-liner",
        "M4x25": "post-screw-[12]--?1",
        "M4x16": "cover-screw--?1",
    }
    for r in read(DEST / "fit-study-bom.csv"):
        if r["item"] in hardware:
            qty = int(r["quantity"])
            add(
                "stator clamps",
                r["item"],
                qty,
                "each",
                r["fit-study specification"],
                "Modeled",
                r"J[1-6]-bank[02]-" + hardware[r["item"]],
                qty,
            )
    gravity = json.loads((OUT / "routed-gravity.json").read_bytes())
    add(
        "moving power",
        "HELU 25469 free sections",
        round(gravity["free_cable_m"], 6),
        "m",
        "15 modeled sections; see span-arrangement.csv. Add grip lengths, tails and termination allowances after survey.",
        "Fit study; electrical and mechanical qualification open",
        r"P[2-6]-J[1-5]-J[2-6]",
        15,
    )
    for r in read(electrical / "arm-electrical-bom.csv"):
        if r["function"] != "Purchased joint with integrated drive":
            add(
                "arm electrical",
                r["function"],
                r["six-axis qty"],
                "as stated",
                r["selection"],
                "System requirement; branch and interface quantities are logical",
            )
    for r in read(electrical / "six-axis-terminal-tray/tray-bom.csv"):
        add(
            "cabinet tray",
            r["item"],
            r["quantity"],
            "each / set",
            r["order or drawing"] + ". " + r["assembly note"],
            "Separate cabinet tray STEP",
        )
    for r in read(electrical / "bare-board-order.csv"):
        add(
            "bare PCBs",
            r["design"],
            r["quantity per four-knob microscope"],
            "boards",
            f"{r['copper layers']} layers, {r['finished thickness mm']} mm; use the board-specific fabrication ZIP.",
            "KiCad checked; physical bring-up pending",
        )
    for r in read(electrical / "board-population-bom.csv"):
        add(
            "populate " + r["design"],
            r["manufacturer part number"],
            r["order qty before spares"],
            "each",
            r["reference designators"],
            "Population quantity across the four-control workcell",
        )
    for r in read(electrical / "reader-accessories.csv"):
        add(
            "reader accessories",
            r["item"],
            r["quantity"],
            "as stated",
            r["selection"],
            "Workcell-level requirement",
        )
    for item, qty, spec in [
        (
            "Microscope and compatible streaming camera",
            1,
            "Qualify the actual instrument, optical interface, exposure and camera mount.",
        ),
        (
            "Overhead station support",
            1,
            "Locate and support all four indexed posts relative to the arm and microscope.",
        ),
        (
            "Moving cable guidance",
            1,
            "Realize and retain the modeled cable paths under gravity through the articulated travel.",
        ),
        (
            "Drive mates and terminal tails",
            6,
            "Confirm each drive cavity, stock length and exit direction; accounted for functionally in the six DC branches.",
        ),
    ]:
        add(
            "site integration",
            item,
            qty,
            "set" if qty == 1 else "interfaces",
            spec,
            "Selection and physical installation open",
        )
    assert set(assigned) == set(occurrences)
    table(
        OUT / "six-axis-workcell-bom.csv",
        [
            "line",
            "assembly",
            "item",
            "quantity",
            "unit",
            "specification",
            "status",
            "occurrences in 481-solid STEP",
        ],
        lines,
    )
    table(
        OUT / "step-to-bom.csv",
        ["STEP occurrence", "BOM line", "assembly", "item"],
        [[n, *assigned[n]] for n in sorted(assigned)],
    )
    print(len(lines), "BOM lines", len(assigned), "mapped solid occurrences")


if __name__ == "__main__":
    run()
