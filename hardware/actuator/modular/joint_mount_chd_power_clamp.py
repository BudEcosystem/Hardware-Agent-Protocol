"""A removable four-channel jacket clamp on two CHD-20 stator posts, in millimetres."""

import csv
from hashlib import sha256
from itertools import combinations
import json
import math

import cadquery as cq
import numpy as np
from cad import AL, STEEL, disc
from joint_mount_chd_adapter import OUT as CHD, build as joint_parts, cap_thread
from seam_service_cad import bbox, nearby
from check_fit import overlap

OUT = CHD / "metrology/dc-bus/terminals/mechanics/post-clamp"
POST = 68 / math.sqrt(2)
SPLIT = 64.0
Z = 66.0
Z0, Z1 = Z - 9, Z + 9
CHANNELS = (-15.0, -5.0, 5.0, 15.0)
RUBBER = 1150.0  # assumed kg/m³
BOM = [
    (
        "bridge",
        1,
        "6061-T6, machined",
        "Two outward post saddles and inner liner pocket",
    ),
    ("post-cap", 2, "6061-T6, machined", "Through tapped M4×0.7 at two stations"),
    ("jacket-cap", 1, "6061-T6, machined", "Outer split cable cover, hard-stop lands"),
    (
        "liner",
        2,
        "Elastomer, material to qualify",
        "Identical reversible inserts, free groove Ø6.00 mm",
    ),
    ("M4x25", 4, "M4×25 socket head cap screw", "Post attachment"),
    ("M4x16", 2, "M4×16 socket head cap screw", "Jacket cap attachment"),
]


def block(x0, y0, z0, x1, y1, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0))


def rounded_xz(x0, y0, z0, x1, y1, z1, r):
    solid = block(x0, y0, z0, x1, y1, z1)
    return cq.Workplane(obj=solid).edges("|Y").fillet(r).val()


def along_y(x, y, z, rad, length):
    return cq.Solid.makeCylinder(rad, length, cq.Vector(x, y, z), cq.Vector(0, 1, 0))


def socket_screw(x, seat, length, grip):
    return (
        cap_thread(4, 0, length, -grip)
        .rotate((0, 0, 0), (1, 0, 0), -90)
        .translate((x, seat, Z))
    )


def liner(radius, channels=CHANNELS, pocket_depth=5.5):
    part = rounded_xz(-21, SPLIT - pocket_depth, Z - 7, 21, SPLIT, Z + 7, 2.0)
    for x in channels:
        part = part.cut(disc(radius, Z - 8, 16, (x, SPLIT)))
        for z, axis in [(Z - 7, 1), (Z + 7, -1)]:
            flare = cq.Solid.makeCone(
                radius + 0.75,
                radius,
                0.75,
                cq.Vector(x, SPLIT, z),
                cq.Vector(0, 0, axis),
            )
            part = part.cut(flare)
    return part.clean()


def build(
    channels=CHANNELS,
    metal_radius=4.2,
    jacket_radius=3.15,
    pocket_depth=5.5,
    extension=0.0,
):
    # Metal face stops set liner depth. The pocket permits 0.10 mm on the
    # sides and ends for fit; the nominal insert backs seat against the pocket.
    split = SPLIT + extension
    pocket = rounded_xz(
        -21.1, split - pocket_depth, Z - 7.1, 21.1, split + pocket_depth, Z + 7.1, 2.1
    )
    bridge = rounded_xz(-62, POST + 0.25, Z0, 62, SPLIT, Z1, 2.0)
    if extension:
        bridge = bridge.fuse(rounded_xz(-31, SPLIT - 1, Z0, 31, split, Z1, 2.0))
    bridge = bridge.cut(pocket)
    cover = rounded_xz(-31, split, Z0, 31, split + 9, Z1, 2.0).cut(pocket)
    for x in channels:
        metal_clear = disc(metal_radius, Z0 - 1, Z1 - Z0 + 2, (x, split))
        bridge = bridge.cut(metal_clear)
        cover = cover.cut(metal_clear)
    parts = {}
    for i, cx in enumerate((-POST, POST), 1):
        post_bore = disc(6.0, Z0 - 1, 20, (cx, POST))
        bridge = bridge.cut(post_bore)
        cap = rounded_xz(cx - 13, POST - 12, Z0, cx + 13, POST - 0.25, Z1, 2.0).cut(
            post_bore
        )
        for sign in (-1, 1):
            x = cx + 9.5 * sign
            bridge = bridge.cut(along_y(x, POST, Z, 2.2, 18))
            cap = cap.cut(along_y(x, POST - 13, Z, 1.65, 14))
            parts[f"post-screw-{i}-{sign}"] = (
                socket_screw(x, SPLIT, 25, SPLIT - POST + 0.25),
                STEEL,
            )
        parts[f"post-cap-{i}"] = (cap.clean(), AL)
    for sign in (-1, 1):
        x = 26 * sign
        cover = cover.cut(along_y(x, split - 1, Z, 2.2, 11))
        bridge = bridge.cut(along_y(x, split - 11, Z, 1.65, 12))
        parts[f"cover-screw-{sign}"] = (socket_screw(x, split + 9, 16, 9), STEEL)
    parts["bridge"] = (bridge.clean(), AL)
    parts["jacket-cap"] = (cover.clean(), AL)
    # The liner surrounds the nominal installed jacket. Elastomer shape is geometrical;
    # redistributed rubber and rubber contact pressure need testing.
    inner = liner(jacket_radius, channels, pocket_depth).translate((0, extension, 0))
    parts["inner-liner"] = (inner, RUBBER)
    parts["outer-liner"] = (inner.rotate((0, split, 0), (0, split, 1), 180), RUBBER)
    return parts


def append_mesh(mesh, name, s):
    vertices, faces = s.tessellate(0.035, 0.12)
    mesh[name + " vertices"] = np.array([v.toTuple() for v in vertices])
    mesh[name + " faces"] = np.asarray(faces)


def verify_interference(parts):
    hits = []
    for (a, A), (b, B) in combinations(parts.items(), 2):
        if nearby(bbox(A), bbox(B), 0):
            volume = overlap(A, B)
            if volume > 1e-5:
                hits.append((a, b, volume))
    if hits:
        raise ValueError(hits)


def run():
    OUT.mkdir(exist_ok=True, parents=True)
    parts = build()
    machine = {
        "bridge": parts["bridge"][0],
        "jacket-cap": parts["jacket-cap"][0],
        "post-cap": parts["post-cap-2"][0],
        "liner": liner(3.00),
    }
    for name, solid in machine.items():
        assert len(solid.Solids()) == 1 and solid.isValid()
        path = OUT / (name + ".step")
        cq.exporters.export(solid, str(path))
        loaded = cq.importers.importStep(str(path)).val()
        np.testing.assert_allclose(loaded.Volume(), solid.Volume(), rtol=1e-7)
        # Fit models rest on a flat Z face. Source STEP keeps joint coordinates.
        bb = loaded.BoundingBox()
        cq.exporters.export(
            loaded.translate(
                (-(bb.xmin + bb.xmax) / 2, -(bb.ymin + bb.ymax) / 2, -bb.zmin)
            ),
            str(OUT / (name + "-fit.stl")),
            tolerance=0.03,
            angularTolerance=0.10,
        )
    all_parts = {n: s for n, (s, _) in parts.items()}
    jackets = {
        f"jacket-{i}": disc(3.15, Z0 - 4, 26, (x, SPLIT))
        for i, x in enumerate(CHANNELS, 1)
    }
    verify_interference(all_parts | jackets)
    metal = [s for n, s in all_parts.items() if "liner" not in n]
    jacket_gap = min(s.distance(j) for s in metal for j in jackets.values())
    base = {n: s for n, (s, _) in joint_parts().items()}
    compound = cq.Compound.makeCompound(list(all_parts.values()))
    rot = lambda s, k: s.rotate((0, 0, 0), (0, 0, 1), 90 * k)
    clocks = []
    for k in range(4):
        installed = rot(compound, k)
        other = [s for n, s in base.items() if not n.startswith("post-")]
        neighbors = cq.Compound.makeCompound(other)
        v = overlap(installed, cq.Compound.makeCompound(list(base.values())))
        assert v < 1e-5, (k, v)
        clearance = installed.distance(neighbors)
        drivers = [
            rot(along_y(x, seat + 4, Z, 3.5, 65), k)
            for x, seat in [
                *((cx + side * 9.5, SPLIT) for cx in (-POST, POST) for side in (-1, 1)),
                (-26, SPLIT + 9),
                (26, SPLIT + 9),
            ]
        ]
        service = min(
            d.distance(cq.Compound.makeCompound(list(base.values()))) for d in drivers
        )
        assert min(clearance, service) > 1
        clocks.append(
            dict(
                clock_deg=90 * k,
                interference_mm3=v,
                nonpost_joint_gap_mm=clearance,
                driver_to_joint_gap_mm=service,
            )
        )
    # A complete cap and half-insert can be pulled outward. Check the volume
    # swept in the slide direction by a conservative box against the native joint.
    withdraw = block(-31, SPLIT, Z0, 31, SPLIT + 49, Z1)
    assert overlap(withdraw, cq.Compound.makeCompound(list(base.values()))) < 1e-5
    # Deliberate incorrect post pitch must collide with a post on the fitted STEP.
    wrong = compound.translate((1, 0, 0))
    bad = overlap(wrong, cq.Compound.makeCompound(list(base.values())))
    assert bad > 1 and jacket_gap >= 1.04999
    assy = cq.Assembly(name="Power cable post clamp")
    for n, s in all_parts.items():
        assy.add(s, name=n)
    assy.export(str(OUT / "clamp.step"))
    check = cq.importers.importStep(str(OUT / "clamp.step")).val()
    assert check.isValid() and len(check.Solids()) == len(parts)
    prop = {}
    mesh = {}
    for name, (s, rho) in parts.items():
        append_mesh(mesh, name, s)
        # Both liner masses use the free part volume (same rubber before/after assembly).
        mass_shape = machine["liner"] if "liner" in name else s
        mass = mass_shape.Volume() * rho * 1e-9
        prop[name] = dict(
            mass_kg=mass,
            center_m=(np.array(s.Center().toTuple()) / 1000).tolist(),
            inertia_kgm2=(
                np.asarray(cq.Shape.matrixOfInertia(s)) * mass / s.Volume() * 1e-6
            ).tolist(),
        )
    for n, s in jackets.items():
        append_mesh(mesh, n, s)
    np.savez_compressed(OUT / "clamp-mesh.npz", **mesh)
    with (OUT / "bom.csv").open("w", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "Item",
                "Per station",
                "Per four-axis arm",
                "Material / purchase",
                "Service",
            ]
        )
        w.writerows((n, k, k * 4, m, desc) for n, k, m, desc in BOM)
    info = dict(
        parts=prop,
        mass_kg=sum(p["mass_kg"] for p in prop.values()),
        native_solids=len(parts),
        jacket_to_metal_gap_mm=jacket_gap,
        shifted_control_overlap_mm3=bad,
        clocks=clocks,
        post_pitch_mm=2 * POST,
        post_screw_engagement_mm=25 - (SPLIT - POST + 0.25),
        cover_screw_engagement_mm=7.0,
        source_joint_sha256=sha256((CHD / "joint.step").read_bytes()).hexdigest(),
    )
    (OUT / "geometry.json").write_text(
        json.dumps(info, indent=2, allow_nan=False) + "\n"
    )
    print(info["mass_kg"], clocks, flush=True)


if __name__ == "__main__":
    run()
