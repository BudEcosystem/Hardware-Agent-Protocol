"""Build a removable pickup guide and section the resulting station in its CAD datums."""

from hashlib import sha256
import json
from pathlib import Path
import cadquery as cq
import numpy as np
from pickup_guide_geometry import BORE_RADIUS, ENTRY, ENTRY_RADIUS, EXIT, THROAT

HERE = Path(__file__).resolve().parent
DEST = HERE / "generated/post-mount/positioning/station-guide"
MECH = HERE / "workcell/direct_access/mechanical"
Z = 236.0
V = cq.Vector


def cyl(r, a, b, y=0, z=0):
    return cq.Solid.makeCylinder(r, b - a, V(a, y, Z + z), V(1, 0, 0))


def box(a, b, y0, y1, z0, z1):
    return cq.Solid.makeBox(b - a, y1 - y0, z1 - z0, V(a, y0, Z + z0))


def print_fit(name, solid):
    rotated = solid.rotate((0, 0, 0), (0, 1, 0), 90)
    bb = rotated.BoundingBox()
    shape = rotated.translate(
        (-(bb.xmax + bb.xmin) / 2, -(bb.ymax + bb.ymin) / 2, -bb.zmin)
    )
    cq.exporters.export(
        shape, str(DEST / (name + "-fit.stl")), tolerance=0.025, angularTolerance=0.05
    )


def make():
    DEST.mkdir(parents=True, exist_ok=True)
    originals = {
        k: cq.importers.importStep(str(MECH / (k + ".step"))).val()
        for k in ("pickup", "arbor", "post", "bush", "clamp-envelope")
    }
    # Transverse rails remain inside the post width. Screw heads and access axes
    # pass above and below the rails through holes in the outer post face.
    yoke = box(-6, 0, -24, 24, -17, 17).cut(cyl(8, -7, 1))
    for sign in (-1, 1):
        y = sign * 15
        yoke = yoke.fuse(box(EXIT, -6, y - 3, y + 3, -5, 5))
    yoke = (
        yoke.fuse(box(ENTRY, EXIT, -19, 19, -12, 12))
        .clean()
        .cut(cyl(9, ENTRY - 1, EXIT + 1))
    )
    bore = (
        cq.Workplane("XY")
        .moveTo(ENTRY, 0)
        .lineTo(ENTRY, ENTRY_RADIUS)
        .bezier(
            [((ENTRY + THROAT) / 2, BORE_RADIUS), (THROAT, BORE_RADIUS)],
            includeCurrent=True,
        )
        .lineTo(EXIT + 1, BORE_RADIUS)
        .lineTo(EXIT + 1, 0)
        .close()
        .revolve(360, (0, 0), (1, 0))
        .val()
        .translate((0, 0, Z))
    )
    liner = cyl(9, ENTRY, EXIT).cut(bore).clean()
    post = originals["post"]
    screws = []
    for y in (-18, 18):
        for z in (-11, 11):
            yoke = yoke.cut(cyl(2.25, -7, 1, y, z))
            yoke = yoke.cut(cyl(2.35, ENTRY - 1, EXIT + 1, y, z))
            # Nominal major diameter envelope for tapped zones in assembly STEP.
            post = post.cut(cyl(2, 0, 10, y, z))
            screw = cyl(3.5, -10, -6, y, z).fuse(cyl(2, -6, 8, y, z))
            # 3 mm hex key recess; six-sided cut in YZ.
            key = (
                cq.Workplane("YZ")
                .workplane(offset=-10)
                .center(y, Z + z)
                .polygon(6, 3 / np.cos(np.pi / 6))
                .extrude(2)
                .val()
            )
            screws.append(screw.cut(key).clean())
    pins = {}
    for name, y in (("round-dowel", -16), ("diamond-dowel", 16)):
        yoke = yoke.cut(cyl(1.5075, -7.5, 0.01, y))
        post = post.cut(cyl(1.5, -0.01, 6.5, y))
        nose = cyl(1.5, -5, 0, y)
        if name == "diamond-dowel":
            nose = nose.intersect(box(-5, 0, y - 1.35, y + 1.35, -1.55, 1.55))
        pins[name] = nose.fuse(cyl(1.5, 0, 5, y)).clean()
    fixed = {
        **pins,
        "post": post,
        "yoke": yoke,
        "liner": liner,
        "front-bush": originals["bush"],
        "rear-bush": originals["bush"].translate((28, 0, 0)),
        "shaft-collar": originals["clamp-envelope"],
        "arbor": originals["arbor"],
        **{f"screw-{i + 1}": s for i, s in enumerate(screws)},
    }
    pickup = originals["pickup"].rotate((0, 0, 0), (0, 1, 0), 90).translate((-60, 0, Z))
    asm = cq.Assembly()
    pieces = {**fixed, "socket": pickup}
    for k, s in pieces.items():
        assert s.isValid() and len(s.Solids()) == 1
        asm.add(s, name=k)
    overlaps = {}
    for i, (k, s) in enumerate(pieces.items()):
        for n, t in list(pieces.items())[:i]:
            vol = s.intersect(t).Volume()
            if vol > 1e-5:
                overlaps[k + "/" + n] = vol
    assert not overlaps, overlaps
    for k, s in (
        ("yoke", yoke),
        ("liner", liner),
        ("station-post", post),
        ("diamond-dowel", pins["diamond-dowel"]),
    ):
        cq.exporters.export(s, str(DEST / (k + ".step")))
        reopened = cq.importers.importStep(str(DEST / (k + ".step"))).val()
        assert reopened.isValid() and abs(reopened.Volume() - s.Volume()) < 0.001
        if k in ("yoke", "liner"):
            print_fit(k, s)
    colors = {
        "post": (0.45, 0.50, 0.51),
        "liner": (0.80, 0.57, 0.28),
        "yoke": (0.20, 0.39, 0.48),
        "socket": (0.63, 0.65, 0.69),
    }
    render = {}
    for n, s in pieces.items():
        v, f = s.tessellate(0.055, 0.08)
        render[n + "_v"] = np.array([p.toTuple() for p in v])
        render[n + "_f"] = np.array(f, dtype=np.int32)
        render[n + "_rgb"] = np.array(colors.get(n, (0.54, 0.55, 0.57)))
    np.savez_compressed(DEST / "station-mesh.npz", **render)
    asm.save(str(DEST / "guided-station.step"))
    assert len(
        cq.importers.importStep(str(DEST / "guided-station.step")).val().Solids()
    ) == len(pieces)
    checks = []
    for retract in (0, 1, 4, 8, 10, 12, 16, 20, 25):
        s = pickup.translate((-retract, 0, 0))
        checks.append(
            dict(
                retracted_mm=retract,
                liner_gap_mm=s.distance(liner),
                housing_gap_mm=s.distance(yoke),
                arbor_gap_mm=s.distance(originals["arbor"]),
            )
        )
        assert min(s.distance(t) for t in (liner, yoke, originals["arbor"])) > 0
    # Axial service path along screw axis from in front of the holder.
    keys = [cyl(1.75, -75, -10, y, z) for y in (-18, 18) for z in (-11, 11)]
    access = min(k.distance(yoke) for k in keys)
    assert access > 0.55
    # Front corners can obstruct keys; provide thru-holes for tool access if needed.
    report = dict(
        solids=len(pieces),
        source_sha256={
            n: sha256((MECH / (n + ".step")).read_bytes()).hexdigest()
            for n in originals
        },
        nominal_check=checks,
        key_access_gap_mm=access,
        nominal_liner_bore_mm=2 * BORE_RADIUS,
        mouth_entry_diameter_mm=2 * ENTRY_RADIUS,
        yoke_volume_mm3=yoke.Volume(),
        liner_volume_mm3=liner.Volume(),
    )
    (DEST / "cad-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    make()
