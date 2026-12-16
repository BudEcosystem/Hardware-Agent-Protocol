"""Build an output-side static brake coupon on the revised joint for backlash testing."""

from itertools import combinations
import json
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import ring, disc
from joint_mount import produced_parts, mass_profile
from check_fit import overlap
from seam_service_cad import bbox, nearby

OUT = (
    Path(__file__).resolve().parent
    / "generated/post-mount/dynamic-loads/power/brake-faults/coupon"
)


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, (x0, y0, z0))


def clock(shape, a):
    return shape.rotate((0, 0, 0), (0, 0, 1), a)


def hex_head(x, y, z, af, h):
    return (
        cq.Workplane("XY")
        .polygon(6, 2 * af / np.sqrt(3))
        .extrude(h)
        .val()
        .translate((x, y, z))
    )


def locating_pin(y):
    return cq.Solid.makeCone(1.5, 1.6, 10, (71.5, y, 113), (0, 0, 1))


def clamp():
    # All upper and lower parts reflect about the mid-plane of the disc.
    yoke = box(65, 74, -17, 17, 117, 123).fuse(
        box(68, 74, -7.5, 7.5, 123, 165.75),
        box(53.5, 74, -7.5, 7.5, 141.25, 147.25),
        box(53.5, 74, -7.5, 7.5, 159.75, 165.75),
    )
    for z in (141.25, 159.75):
        yoke = yoke.cut(disc(2.5, z - 0.1, 6.2, (59.5, 0)))
        for y in (-4.9, 4.9):
            yoke = yoke.cut(disc(1.002, z - 0.1, 6.2, (59.5, y)))
    parts = {}
    for i, y in enumerate((-9.8, 9.8), 1):
        pin = locating_pin(y)
        parts[f"locating-pin-{i}"] = pin
        yoke = yoke.cut(pin)
    for i, y in enumerate((-13.2, 13.2), 1):
        hole = (67.8, y)
        yoke = yoke.cut(disc(2.25, 116, 8, hole))
        parts[f"foot-screw-{i}"] = (
            disc(1.6, 109, 14, hole)
            .fuse(disc(3.5, 123, 4, hole))
            .cut(hex_head(67.8, y, 125, 3, 3))
            .clean()
        )
    parts["yoke"] = yoke.clean()
    bottom = dict(
        shoe=box(54, 65, -7, 7, 148.85, 150.85),
        facing=box(54, 65, -7, 7, 150.85, 151.85),
        adjuster=disc(2.45, 138.85, 10, (59.5, 0))
        .fuse(hex_head(59.5, 0, 132.85, 10, 6))
        .clean(),
    )
    for y in (-4.9, 4.9):
        # Shouldered guide geometry is machined integral with the backing for this coupon.
        bottom["shoe"] = bottom["shoe"].fuse(disc(1, 140.85, 8, (59.5, y))).clean()
    for n, s in bottom.items():
        parts["lower-" + n] = s
        parts["upper-" + n] = s.mirror("XY", (0, 0, 153.5))
    return parts


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    joint = {n: s for n, (s, _) in produced_parts().items()}
    joint["output-adapter"] = joint["output-adapter"].fuse(ring(66, 47, 152, 3)).clean()
    templates = clamp()
    parts = joint.copy()
    for bank, ang in enumerate((15, 195), 1):
        for y in (-9.8, 9.8):
            joint["mount-ring"] = (
                joint["mount-ring"].cut(clock(locating_pin(y), ang)).clean()
            )
        for y in (-13.2, 13.2):
            joint["mount-ring"] = (
                joint["mount-ring"]
                .cut(clock(disc(1.65, 106, 12, (67.8, y)), ang))
                .clean()
            )
        parts.update({f"clamp{bank}-{n}": clock(s, ang) for n, s in templates.items()})
    parts["mount-ring"] = joint["mount-ring"]
    assert all(s.isValid() and len(s.Solids()) == 1 for s in parts.values())
    # Recheck original geometry with the modified rotor and mount as well as new hardware.
    boxes = {n: bbox(s) for n, s in parts.items()}
    largest = 0.0
    for a, b in combinations(parts, 2):
        if nearby(boxes[a], boxes[b], 0.001):
            v = overlap(parts[a], parts[b])
            largest = max(largest, v)
            if v > 1e-4:
                raise ValueError(f"{a} interferes with {b}: {v}")
    rotor = parts["output-adapter"]
    for ang in (-65, -30, 30, 65):
        rot = clock(rotor, ang)
        for n in parts:
            if n.startswith("clamp") and nearby(bbox(rot), boxes[n], 0.001):
                assert overlap(rot, parts[n]) < 1e-4
    # On the restrained bench each open yoke slides on radially, then its
    # fitted locating pins and four-foot-screw set are installed from above.
    for bank, ang in enumerate((15, 195), 1):
        clamp_solids = [
            s
            for n, s in parts.items()
            if n.startswith(f"clamp{bank}-")
            and "locating-pin" not in n
            and "foot-screw" not in n
        ]
        for offset in (0, 1, 3, 6, 10, 20, 35):
            delta = offset * np.array(
                [np.cos(np.radians(ang)), np.sin(np.radians(ang)), 0]
            )
            for base in clamp_solids:
                slide = base.translate(delta.tolist())
                for name, s in joint.items():
                    if nearby(bbox(slide), boxes[name], 0.001):
                        assert overlap(slide, s) < 1e-4
    # At nominal seating each facing reaches the rotor exactly at 0.15 mm.
    for bank in (1, 2):
        for side, sign in (("lower", 1), ("upper", -1)):
            pad = parts[f"clamp{bank}-{side}-facing"]
            assert pad.translate((0, 0, sign * 0.15)).distance(rotor) < 1e-6
            assert overlap(pad.translate((0, 0, sign * 0.16)), rotor) > 1
    assy = cq.Assembly()
    placement = []
    mesh = {}
    for n, s in parts.items():
        assy.add(s, name=n)
        # Mesh in the part envelope's local coordinates, with its own instance transform.
        center = np.asarray(s.Center().toTuple())
        verts, faces = s.tessellate(0.08, 0.16)
        mesh[n + " vertices"] = np.array([v.toTuple() for v in verts]) - center
        mesh[n + " faces"] = np.asarray(faces)
        matrix = np.eye(4)
        matrix[:3, 3] = center
        placement.append([n, n, matrix.tolist()])
    step = OUT / "restrained-joint.step"
    assy.export(str(step))
    readback = cq.importers.importStep(str(step)).val().Solids()
    np.testing.assert_allclose(
        sorted(s.Volume() for s in readback),
        sorted(s.Volume() for s in parts.values()),
        rtol=1e-7,
    )
    np.savez_compressed(OUT / "mesh.npz", **mesh)
    (OUT / "placement.json").write_text(json.dumps(placement) + "\n")
    for n, s in dict(
        yoke=templates["yoke"],
        shoe=templates["lower-shoe"],
        rotor=rotor,
        mount=joint["mount-ring"],
    ).items():
        cq.exporters.export(s, str(OUT / (n + ".step")))
    steel = 7850e-9
    shell = produced_parts()
    baseline = sum(s.Volume() * rho * 1e-9 for s, rho in shell.values())
    added = sum(
        s.Volume() * (1800e-9 if n.endswith("facing") else steel)
        for n, s in parts.items()
        if n.startswith("clamp")
    )
    delta = (
        added
        + rotor.Volume() * steel
        - shell["output-adapter"][0].Volume() * shell["output-adapter"][1] * 1e-9
        + (joint["mount-ring"].Volume() - shell["mount-ring"][0].Volume())
        * shell["mount-ring"][1]
        * 1e-9
    )
    weighted = {}
    for name, shape in parts.items():
        density = shell[name][1] if name in shell else 7850.0
        if name == "output-adapter":
            density = 7850.0
        if name.endswith("facing"):
            density = 1800.0
        weighted[name] = (shape, density)
    mass = mass_profile(weighted)
    mass["revision"] = "TA90-A/output-clamp-bench-1"
    mass["remaining_joint_allowance_kg"] = mass_profile(shell)[
        "remaining_joint_allowance_kg"
    ]
    (OUT / "inertias.json").write_text(json.dumps(mass, indent=2) + "\n")
    source = OUT.parents[3] / "layout.json"
    spec = json.loads(source.read_text())
    spec["joint_mount"] = mass["revision"]
    (OUT / "layout.json").write_text(json.dumps(spec, indent=2) + "\n")
    report = dict(
        components=len(parts),
        largest_overlap_mm3=largest,
        moving_mass_change_kg=rotor.Volume() * steel
        - shell["output-adapter"][0].Volume() * shell["output-adapter"][1] * 1e-9,
        stock_parts_mass_kg=baseline,
        coupon_mass_delta_kg=delta,
        face_gap_mm=parts["clamp1-lower-facing"].distance(rotor),
        upper_gap_mm=parts["clamp1-upper-facing"].distance(rotor),
        frontmost_bracket_mm=max(
            s.BoundingBox().zmax for n, s in parts.items() if n.startswith("clamp")
        ),
        sampled_radial_installation_offsets_mm=[0, 1, 3, 6, 10, 20, 35],
        rotor_angles_deg=[-65, -30, 0, 30, 65],
    )
    np.testing.assert_allclose(
        [report["face_gap_mm"], report["upper_gap_mm"]], 0.15, atol=1e-6
    )
    (OUT / "fit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    build()
