"""Combine the configurable arm, camera, cable and frame BOMs without double-counting shared fittings."""

import csv
from itertools import groupby

from motor_harness import BASE, DEST, ROOT, Layout


def table(name):
    with (ROOT / name).open(newline="") as f:
        return list(csv.DictReader(f))


def main():
    out = DEST / "rack-f"
    layouts = [
        Layout.read(BASE / name)
        for name in (
            "six-axis-360-ace-rack-f.json",
            "six-axis-180-2link-ace-rack-f.json",
        )
    ]
    qty = [
        {
            part: sum(n == part for n, _ in layout.modules)
            for part in ("joint", "link", "elbow")
        }
        for layout in layouts
    ]
    rows = []

    def add(group, item, counts, units, spec, source):
        rows.append([group, item, *counts, units, spec, source])

    for row in table("bom.csv"):
        item = row["Item"]
        if item in ("Elbow body", "Instrument cup tool", "Module interface fasteners"):
            continue
        add(
            "Arm",
            item,
            [
                sum(
                    q[p] * int(row[col])
                    for p, col in [
                        ("joint", "Per rotary joint"),
                        ("link", "Per straight link"),
                        ("elbow", "Per elbow"),
                    ]
                )
                for q in qty
            ],
            "ea",
            row["Specification"],
            "bom.csv",
        )
    add(
        "Arm",
        "Module, base and tool interface screws",
        [4 * (len(layout.modules) + 1) for layout in layouts],
        "screw and washer set",
        "M6 × 20 nominal, four per registered seam including both end fittings",
        "bom.csv and camera-wrist-bom.csv",
    )
    for row in table("guided-camera-bom.csv"):
        if row["Item"] in (
            "TA90-A clock pin",
            "Base and tool grip kits",
            "Powered joint",
        ):
            continue
        n = int(row["Per six-axis installation"])
        add(
            "Guided elbow and lead",
            row["Item"],
            [n, n],
            "ea",
            row["Specification and scope"],
            "guided-camera-bom.csv",
        )
    for row in table("camera-wrist-bom.csv"):
        if row["Item"] not in (
            "Base adapter and locating key",
            "Terminal carrier",
            "Clamp saddle",
            "Clamp cap",
            "Liner cap and saddle halves",
            "Closure screws",
            "Saddle mounting screws",
            "Base anchors",
        ):
            continue
        n = int(row["Qty"].split()[0])
        add(
            "Camera installation",
            row["Item"],
            [n, n],
            "sets" if "sets" in row["Qty"] else "ea",
            row["Specification"],
            "camera-wrist-bom.csv",
        )
    for row in table("camera-head-bom.csv"):
        if row["Item"] in ("Terminal carrier and clamp", "Tail"):
            continue
        n = row["Quantity"] if row["Item"] != "Optical relay" else "TBD"
        add(
            "Camera installation",
            row["Item"],
            [n, n],
            "ea",
            row["Part or drawing"] + " — " + row["Disposition"],
            "camera-head-bom.csv",
        )
    add(
        "Camera installation",
        "Fixed network termination",
        [1, 1],
        "ea",
        "Select shielded mating termination for installed lead and switch",
        "camera-wrist-bom.csv",
    )
    for row in table("motor-harness-bom.csv"):
        if row["Item"] in ("Motor boot", "Feedback boot", "Fixed support terminal"):
            continue
        n = int(row["Full six axes"])
        add(
            "Stator harness",
            row["Item"],
            [n, n],
            "ea",
            row["Specification"],
            "motor-harness-bom.csv",
        )
    for branch in ("motor", "feedback"):
        for length in (120, 240):
            long_count = sum(
                n.endswith("-" + branch)
                for n in layouts[0].harness["sleeves"]["long_leads"]
            )
            n = long_count if length == 240 else 6 - long_count
            add(
                "Stator harness",
                f"{branch} sleeve {length} mm",
                [n, n],
                "ea",
                f"{12 if branch == 'motor' else 10} mm bore, neutral length {length} mm",
                "installation.json and rack-d/sleeve-sections.pdf",
            )
    frame = table("generated/motor-harness/rack-f/frame-bom.csv")
    for (section, length), group in groupby(
        sorted(frame, key=lambda r: (r["Section mm"], r["Length mm"])),
        lambda r: (r["Section mm"], r["Length mm"]),
    ):
        count = len(list(group))
        add(
            "Stationary support",
            section,
            [count, count],
            "ea",
            f"Cut length {length} mm"
            if length
            else "Swivel envelope at scheduled datum. Internal mechanism pending.",
            "frame-bom.csv",
        )
    add(
        "Drive cabinet",
        "Matched six-axis servo channels",
        [6, 6],
        "channels",
        "Select ordered FHA-C encoder, brake and supply variants with amplifier supplier",
        "motor-harness.md",
    )
    add(
        "Drive cabinet",
        "Cabinet, safety, power and field wiring",
        ["TBD", "TBD"],
        "installation",
        "Includes brake control, protective earth, shield terminations and validated stops",
        "workcell/electronics/README.md",
    )
    add(
        "Stationary support",
        "Foot fixation and joint fabrication",
        ["TBD", "TBD"],
        "installation",
        "Select anchorage for site substrate and qualify the frame joints",
        "frame-compliance.json",
    )
    with (out / "configured-bom.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Group",
                "Item",
                "Compact quantity",
                "Two-link quantity",
                "Unit",
                "Specification or open selection",
                "Source schedule",
            ]
        )
        writer.writerows(rows)


if __name__ == "__main__":
    main()
