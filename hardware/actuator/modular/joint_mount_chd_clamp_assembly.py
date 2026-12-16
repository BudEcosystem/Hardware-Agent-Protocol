"""Reopen the manufactured joint, measure the clamp service paths and export the four-axis BOM."""

import csv
import json
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import location
from check_fit import overlap
from joint_mount_chd_power_clamp import CHD, OUT, POST, SPLIT, Z, along_y, block


def load(path):
    return cq.importers.importStep(str(path)).val()


def run():
    joint = load(CHD / "joint.step")
    clamp = load(OUT / "clamp.step")
    cap = load(OUT / "post-cap.step")
    cover = load(OUT / "jacket-cap.step")
    bridge = load(OUT / "bridge.step")
    liner = load(OUT / "liner.step")
    assert all(s.isValid() for s in (joint, clamp, cap, cover, bridge, liner))
    native = []
    for clock in (0, 90, 180, 270):
        shape = clamp.rotate((0, 0, 0), (0, 0, 1), clock)
        native.append(overlap(shape, joint))
    assert max(native) < 1e-5
    # Each opposing fastener is outside the channel cover. Test access for
    # all six from the head top outward, against the actual neighboring pieces.
    driver_gaps = []
    for x, seat, neighbor in [
        *((cx + sign * 9.5, SPLIT, cover) for cx in (-POST, POST) for sign in (-1, 1)),
        (-26, SPLIT + 9, bridge),
        (26, SPLIT + 9, bridge),
    ]:
        driver = along_y(x, seat + 4, Z, 3.5, 65)
        driver_gaps.append(min(driver.distance(joint), driver.distance(neighbor)))
    assert min(driver_gaps) > 1
    # Entire 40 mm outward cover-removal corridor, including the cover width.
    cover_sweep = block(-31, SPLIT, Z - 9, 31, SPLIT + 49, Z + 9)
    assert overlap(cover_sweep, joint) < 1e-5
    # Sample the positive-X post cap's two-stage service motion past the
    # cage. The mirrored cap uses the same motion with X reversed.
    # Report penetration explicitly if the initial inward release hits the drive.
    path = [(0, -y, 0) for y in range(0, 19, 2)]
    path += [(x, -18, 0) for x in range(2, 53, 2)]
    service = []
    for dx, dy, dz in path:
        moved = cap.translate((dx, dy, dz))
        service.append(dict(offset_mm=[dx, dy, dz], overlap_mm3=overlap(moved, joint)))
    frames = [
        np.array(t)
        for _, key, t in json.loads((CHD / "arm-placement.json").read_bytes())[
            "chd-arm"
        ]
        if key == "joint/rear-plate"
    ]
    assert len(frames) == 4
    arm = load(CHD / "arm.step")
    assembly = cq.Assembly(name="CHD-20 pickup with four post clamps")
    assembly.add(arm, name="Pickup structure")
    for i, frame in enumerate(frames, 1):
        assembly.add(clamp, name=f"Stator clamp {i}", loc=location(frame))
    out = OUT / "installed-arm.step"
    assembly.export(str(out))
    reopened = load(out)
    assert (
        reopened.isValid()
        and len(reopened.Solids()) == len(arm.Solids()) + 4 * len(clamp.Solids()) == 279
    )
    np.testing.assert_allclose(
        reopened.Volume(), arm.Volume() + 4 * clamp.Volume(), rtol=1e-7
    )
    with (CHD / "configured-arm-bom.csv").open() as f:
        items = list(csv.reader(f))
    with (OUT / "bom.csv").open() as f:
        for r in csv.DictReader(f):
            items.append(
                [
                    "Power clamp " + r["Item"],
                    r["Per four-axis arm"],
                    r["Material / purchase"] + ". " + r["Service"],
                ]
            )
    with (OUT / "configured-arm-bom.csv").open("w", newline="") as f:
        csv.writer(f).writerows(items)
    report = dict(
        reopened_arm_solids=len(reopened.Solids()),
        hardware_piece_count=sum(int(r[1]) for r in items[1:]),
        quarter_clock_overlap_mm3=native,
        driver_clearance_mm=driver_gaps,
        outward_cover_sweep_mm=40,
        post_cap_sampled_release=service,
    )
    (OUT / "assembly-readback.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
