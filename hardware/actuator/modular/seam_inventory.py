"""Expand one TA90-A structural layout and identify each serviceable intermodule fastener."""

import argparse
import csv
from collections import Counter
from pathlib import Path

from kit import Layout, ROOT

SERVICE_ITEM = "Flanged intermodule screw"
SERVICE_PROFILE = "TA90-A/7380-2-M6x20-w1.6/r1"
WASHER_ITEM = "Intermodule flat washer"
# Count, first angle, pitch diameter, base height, radius and height in mm.
JOINT_HARDWARE_ENVELOPES = (
    (4, 45, 136, -7.6, 6, 7.6),
    (4, 45, 136, 117, 6, 7.6),
    (6, 0, 118, 129, 5, 6.0),
    (6, 90, 60, 154.5, 4.5, 5.0),
)
POST_MOUNT_ITEMS = {
    "Mount ring": (
        "Tapped mount ring",
        1,
        "6061-T6 ring; four M6 x 1 through taps on Ø136 mm PCD at 45 degrees",
        "Inspect full threads and motor-seat flatness.",
    ),
    "Threaded standoff": (
        "Male-ended standoff",
        4,
        "Steel Ø12 mm; 97 mm shoulder span; upper M6 x 1 end; lower M6 x 1 blind tap",
        "Upper projection 8.5 mm; 10 mm wrench flats. Inspect threads and shoulder squareness.",
    ),
    "Standoff screws": (
        "Rear standoff screw",
        4,
        "M6 x 20 socket head cap screw",
        "One per rear post. Inspect nominal 8.4 mm penetration and proof-load the completed joint.",
    ),
    "Standoff washers": (
        "Rear standoff washer",
        4,
        "M6 flat steel washer; nominal OD12 x ID6.4 x 1.6 mm",
        "One under each rear screw. Upper post shoulders seat directly against the mount ring.",
    ),
}
PART_COLUMNS = {
    "joint": "Per rotary joint",
    "link": "Per straight link",
    "elbow": "Per elbow",
}


def component_step(kind, layout=None):
    base = ROOT / "generated"
    if kind == "joint" and layout is not None and layout.joint_mount:
        return getattr(layout, "service_joint_step", base / "post-mount/joint.step")
    return base / (kind + ".step")


def structural_inventory(layout):
    joint_mount = layout.joint_mount
    if layout.guided_camera_deg_per_m or layout.retainer_model or layout.motor_harness:
        raise ValueError(
            "use the configured guided-elbow, retainer or harness BOM for this installation"
        )
    counts = Counter(part for part, _ in layout.modules)
    with (ROOT / "bom.csv").open(newline="") as f:
        catalog = list(csv.DictReader(f))
    result = []
    for part in catalog:
        quantity = sum(
            counts[kind] * int(part[column]) for kind, column in PART_COLUMNS.items()
        )
        if joint_mount and part["Item"] in POST_MOUNT_ITEMS:
            item, per_joint, spec, scope = POST_MOUNT_ITEMS[part["Item"]]
            result.append((item, per_joint * counts["joint"], spec, scope))
            continue
        if quantity:
            result.append(
                (part["Item"], quantity, part["Specification"], part["Scope"])
            )
    screws = 4 * (len(layout.modules) - 1)
    for name in (SERVICE_ITEM, WASHER_ITEM):
        (part,) = [p for p in catalog if p["Item"] == name]
        result.append((name, screws, part["Specification"], part["Scope"]))
    result.extend(
        [
            (
                "Anchor to first module",
                4,
                "Installation-selected hardware",
                "Confirm mounting substrate, grip, depth and access.",
            ),
            (
                "Last module to tool",
                4,
                "Installation-selected hardware if a tool is fitted",
                "Count four stations; select the actual terminal stack.",
            ),
        ]
    )
    return result


def write_inventory(layout, destination):
    joint_mount = layout.joint_mount
    with destination.open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "Assembly ID",
                *(["Joint mount revision"] if joint_mount else []),
                "Item",
                "Quantity or mounting stations",
                "Specification",
                "Scope",
            ]
        )
        for row in structural_inventory(layout):
            writer.writerow(
                [layout.identity, *([joint_mount] if joint_mount else []), *row]
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    write_inventory(Layout.read(args.layout), args.out)
