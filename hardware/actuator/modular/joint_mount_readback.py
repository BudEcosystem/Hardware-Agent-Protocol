"""Check every material pair and BOM item against the reimported pickup-arm STEP."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import cadquery as cq
import numpy as np
from scipy.optimize import linear_sum_assignment

from cad import clock_pin, elbow, link, location
from check_fit import overlap
from kit import EXITS
from joint_mount import produced_parts, moving_piece
from seam_service_cad import bbox, nearby, seated

ITEM = {
    "rear-plate": "Rear plate",
    "mount-ring": "Tapped mount ring",
    "output-adapter": "Output adapter",
    "drive-envelope": "Commercial braked actuator",
    "drive-nose": None,
    "link": "Straight link body",
    "elbow": "Elbow body",
    "joint-key": "Locating pin",
    "link-key": "Locating pin",
    "elbow-key": "Locating pin",
    "seam/screw": "Flanged intermodule screw",
    "seam/washer": "Intermodule flat washer",
    "post": "Male-ended standoff",
    "rear-screw": "Rear standoff screw",
    "rear-washer": "Rear standoff washer",
    "housing-screw": "Housing screws",
    "housing-washer": "Housing washers",
    "rotor-screw": "Rotor screws",
}


def check(folder):
    poses = json.loads((folder / "placement.json").read_text())
    joint = produced_parts()
    shapes = {"joint/" + n: s for n, (s, _) in joint.items()}
    for k, part in (("link", link()), ("elbow", elbow())):
        shapes[k + "/" + k] = part
        shapes[k + "/" + k + "-key"] = clock_pin().moved(location(EXITS[k]))
    shapes.update(
        zip(
            ("seam/screw", "seam/washer"),
            sorted(seated().Solids(), key=lambda s: -s.Volume()),
            strict=True,
        )
    )
    # Recover correspondence by geometry, independent of importer solid order.
    solid = cq.importers.importStep(str(folder / "structure.step")).val().Solids()
    observed = np.array([[*s.Center().toTuple(), s.Volume()] for s in solid])
    expected = []
    items = Counter()
    for _, kind, matrix in poses:
        s = shapes[kind]
        v = np.array([*s.Center().toTuple(), 1])
        expected.append([*(matrix @ v)[:3], s.Volume()])
        label = kind if kind.startswith("seam/") else kind.split("/")[1]
        if label.rsplit("-", 1)[-1].isdigit():
            label = label.rsplit("-", 1)[0]
        if ITEM[label]:
            items[ITEM[label]] += 1
    expected = np.array(expected)
    difference = expected[:, None, :] - observed
    left, right = linear_sum_assignment(np.linalg.norm(difference, axis=2))
    residual = difference[left, right]
    if (
        len(left) != len(solid)
        or len(left) != len(poses)
        or np.max(abs(residual)) > 1e-4
    ):
        raise ValueError("could not reconcile STEP solids and installed poses")
    with (folder / "configured-bom.csv").open() as f:
        procurement = {
            r["Item"]: int(r["Quantity or mounting stations"])
            for r in csv.DictReader(f)
            if r["Item"] not in ("Anchor to first module", "Last module to tool")
        }
    if items != procurement:
        raise ValueError("procurement quantities differ by item")
    boxes = [bbox(s) for s in solid]
    pairs = 0
    peak = 0.0
    threads = {}
    names = {j: poses[i][0] for i, j in zip(left, right, strict=True)}
    for i, (a, bb) in enumerate(zip(solid, boxes, strict=True)):
        for j in range(i):
            if nearby(bb, boxes[j], 1e-4):
                pairs += 1
                amount = overlap(a, solid[j])
                if amount > 1e-4:
                    pair = sorted((names[i], names[j]))
                    parent, fastener = pair
                    if fastener.startswith("seam-") and fastener.endswith("-screw"):
                        module = int(fastener.split("-")[1])
                        receiving = {
                            f"{module:02d}-joint-output-adapter",
                            f"{module:02d}-link-link",
                            f"{module:02d}-elbow-elbow",
                        }
                        # The intermodule STEP uses a full M6 major diameter
                        # over exactly 8.4 mm of intentional tap engagement.
                        if (
                            parent in receiving
                            and abs(amount - np.pi * (3**2 - 2.5**2) * 8.4) < 1e-4
                        ):
                            threads[fastener] = amount
                            continue
                peak = max(peak, amount)
                if amount > 1e-4:
                    raise ValueError(
                        f"STEP interferes at solids {i}, {j} by {amount} mm3"
                    )
    if len(threads) != items["Flanged intermodule screw"]:
        raise ValueError("missing expected threaded seats")
    moving = cq.Compound.makeCompound(
        [s for n, (s, _) in joint.items() if moving_piece(n)]
    )
    stator = cq.Compound.makeCompound(
        [s for n, (s, _) in joint.items() if not moving_piece(n)]
    )
    angles = [-65, -45, -22.5, 0, 22.5, 45, 65]
    rotary = [overlap(moving.rotate((0, 0, 0), (0, 0, 1), a), stator) for a in angles]
    if max(rotary) > 1e-4:
        raise ValueError("internal rotor interference")
    report = dict(
        item_counts=items,
        verified_thread_engagements=len(threads),
        solids=len(solid),
        exact_pair_checks=pairs,
        material_overlap_mm3=peak,
        max_center_error_mm=float(np.max(np.linalg.norm(residual[:, :3], axis=1))),
        max_volume_error_mm3=float(np.max(abs(residual[:, 3]))),
        rotor_angles_deg=angles,
        rotor_overlap_mm3=rotary,
    )
    (folder / "structure-readback.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    check(p.parse_args().folder)
