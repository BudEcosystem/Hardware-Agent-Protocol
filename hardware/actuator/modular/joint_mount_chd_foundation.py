"""Fit a stationary arm foot and bench plate against the manufactured CHD joint."""

import csv
from hashlib import sha256
import json
from pathlib import Path

import cadquery as cq
from cad import clock_pin, disc, ring
from joint_mount import centers, screw

ROOT = Path(__file__).resolve().parent
CHD = ROOT / "generated/post-mount/chd-20"
OUT = CHD / "foundation"
STOCK = ROOT / "generated/camera-wrist/base.step"


def load(path):
    return cq.importers.importStep(str(path)).val()


def material_overlap(a, b):
    return sum(s.Volume() for s in a.intersect(b).Solids())


def run():
    OUT.mkdir(exist_ok=True)
    joint = load(CHD / "joint.step")
    stock = load(STOCK)
    foot = stock
    support = cq.Solid.makeBox(180, 180, 12, cq.Vector(-90, -90, -22))
    support = support.cut(disc(28, -23, 14))
    anchors = list(centers(4, 58, 0))
    corners = [(x, y, 0) for x in (-75, 75) for y in (-75, 75)]
    for x, y, _ in centers(4, 68, 45):
        foot = foot.cut(disc(8, -11, 12, (x, y)))
    for x, y, _ in anchors:
        support = support.cut(disc(3.3, -23, 14, (x, y)))
    for x, y, _ in corners:
        support = support.cut(disc(4.5, -23, 14, (x, y)))
    for label, part in [("scalloped-foot", foot), ("support-plate", support)]:
        cq.exporters.export(part, str(OUT / (label + ".step")))
    foot, support = [
        load(OUT / (label + ".step")) for label in ("scalloped-foot", "support-plate")
    ]
    pieces = {
        "CHD root joint": joint,
        "Scalloped foot": foot,
        "Support plate": support,
        "Base clock pin": clock_pin(),
    }
    for i, xy in enumerate(anchors, 1):
        pieces[f"Plate anchor {i}"] = screw(6, 20, -23.6, 13.6, upward=True).translate(
            xy
        )
        pieces[f"Plate washer {i}"] = ring(6, 3.2, -23.6, 1.6).translate(xy)
    for i, xy in enumerate(centers(4, 40, 45), 1):
        pieces[f"Base seam screw {i}"] = screw(6, 20, 11.6, 11.6).translate(xy)
        pieces[f"Base seam washer {i}"] = ring(6, 3.2, 10, 1.6).translate(xy)
    assy = cq.Assembly(name="CHD root and bench support")
    for label, part in pieces.items():
        assy.add(part, name=label)
    assy.save(str(OUT / "root-installation.step"))
    # Exact solid booleans on reimported manufacturing geometry.
    checks = []
    for i, (a, s) in enumerate(pieces.items()):
        for b, t in list(pieces.items())[i + 1 :]:
            v = material_overlap(s, t)
            if v > 1e-5:
                raise ValueError((a, b, v))
            checks.append(v)
    old, gaps = [], []
    for s in joint.Solids():
        if s.BoundingBox().zmin < -0.01:
            old.append(material_overlap(stock, s))
            gaps.append(foot.distance(s))
    assert len(old) == 8 and min(old) > 80 and min(gaps) > 1.99
    # The pilot starts 2 mm before seating. Check the complete input stack
    # while sliding vertically over the mounted foot and its key.
    fixed = cq.Compound.makeCompound([foot, support, pieces["Base clock pin"]])
    travel = [15, 7.6, 3.5, 2, 1, 0.1, 0]
    for dz in travel:
        assert material_overlap(joint.translate((0, 0, dz)), fixed) < 1e-5
    bad_clock = joint.rotate((0, 0, 0), (0, 0, 1), 45)
    clock_fault = material_overlap(bad_clock, fixed)
    assert clock_fault > 100
    for x, y, _ in corners:
        assert material_overlap(support, disc(4, -23, 14, (x, y))) < 1e-6
    dims = dict(
        foot_anchor_xy_mm=[p[:2] for p in anchors],
        frame_bolt_xy_mm=[p[:2] for p in corners],
        foot_contact_z_mm=foot.BoundingBox().zmin,
        frame_contact_z_mm=support.BoundingBox().zmin,
        foot_outer_radius_mm=70.0,
        support_half_width_mm=90.0,
        foot_cg_mm=foot.Center().toTuple(),
        foot_mass_kg=foot.Volume() * 2.70e-6,
        support_mass_kg=support.Volume() * 7.85e-6,
    )
    files = [
        STOCK,
        CHD / "joint.step",
        *[
            OUT / (k + ".step")
            for k in ("scalloped-foot", "support-plate", "root-installation")
        ],
    ]
    result = dict(
        dimensions=dims,
        sha256={
            str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in files
        },
        original_intersections_mm3=old,
        scallop_clearances_mm=gaps,
        installed_pair_checks=len(checks),
        maximum_pair_overlap_mm3=max(checks),
        axial_insertion_samples_mm=travel,
        misclock_45deg_intersection_mm3=clock_fault,
        inner_anchor_engagement_mm=6.4,
        inner_anchor_tip_to_root_face_mm=3.6,
        root_seam_engagement_mm=8.4,
        root_seam_tip_to_support_mm=1.6,
    )
    (OUT / "fit.json").write_text(json.dumps(result, indent=2) + "\n")
    with (OUT / "installation-bom.csv").open("w", newline="") as h:
        w = csv.writer(h)
        w.writerow(["Installation item", "Qty", "Specification and scope"])
        w.writerows(
            [
                ("Root foot", 1, "6061-T6. Modified TA90-A base. STEP in this folder."),
                (
                    "Support plate",
                    1,
                    "180 x 180 x 12 mm steel plate. STEP in this folder.",
                ),
                ("Base locating key", 1, "Existing TA90-A diamond pin."),
                (
                    "Root-to-foot screw and washer",
                    4,
                    "M6 x 20 socket screw and 1.6 mm washer. 8.4 mm nominal engagement.",
                ),
                (
                    "Support-to-foot screw and washer",
                    4,
                    "M6 x 20 socket screw and 1.6 mm washer. 6.4 mm nominal engagement.",
                ),
                (
                    "Frame fastener set",
                    4,
                    "M8 clearance on 150 mm square. Grip, grade, retention and clamp load depend on actual frame.",
                ),
                (
                    "Frame",
                    1,
                    "Installation-selected. Support plate at four corners and allow underside access to M6 fasteners and center bore.",
                ),
            ]
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    run()
