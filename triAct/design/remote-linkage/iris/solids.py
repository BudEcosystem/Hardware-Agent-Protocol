"""Generate the individual AX07 linkage solids and fabrication STEP in installed mm. CadQuery 2.6."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED
import json, math
import cadquery as cq

P = Path(__file__).resolve().parent
parts = {}


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, (x0, y0, z0))


def cyl(axis, u, v, a, b, r):
    start = {"x": (a, u, v), "y": (u, a, v), "z": (u, v, a)}[axis]
    direction = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[axis]
    return cq.Solid.makeCylinder(r, b - a, start, direction)


def join(*solids):
    return solids[0].fuse(*solids[1:]).clean() if len(solids) > 1 else solids[0]


def minus(s, *cuts):
    return s.cut(*cuts).clean()


def ring(axis, u, v, a, b, outer, inner):
    return minus(cyl(axis, u, v, a, b, outer), cyl(axis, u, v, a - 1, b + 1, inner))


def part(name, s, mat, kin="fixed", process="stock"):
    assert s.isValid() and len(s.Solids()) == 1, (name, len(s.Solids()))
    parts[name] = (s, mat, kin, process)


def hexagon(axis, u, v, a, b, flats):
    radius = flats / math.sqrt(3)
    points = [
        (
            radius * math.cos(math.pi / 6 + i * math.pi / 3),
            radius * math.sin(math.pi / 6 + i * math.pi / 3),
        )
        for i in range(6)
    ]
    # Local extrusion in +Z, then map to the requested longitudinal axis.
    s = cq.Workplane("XY").polyline(points).close().extrude(b - a).val()
    if axis == "y":
        return s.rotate((0, 0, 0), (1, 0, 0), -90).translate((u, a, v))
    if axis == "x":
        return s.rotate((0, 0, 0), (0, 1, 0), 90).translate((a, u, v))
    return s.translate((u, v, a))


def screw(axis, u, v, a, b, r, head, h, side):
    sa, sb = (a - h, a) if side < 0 else (b, b + h)
    s = join(cyl(axis, u, v, a, b, r), cyl(axis, u, v, sa, sb, head))
    socket = (sa - 0.2, sa + h * 0.56) if side < 0 else (sb - h * 0.56, sb + 0.2)
    return minus(
        s, hexagon(axis, u, v, *socket, 1.3 if r < 1 else 1.5 if r == 1 else 2.5)
    )


def emit():
    # The rib and nut carrier form one warm-pressed/printed body, with no joint inside the cup sweep.
    reaction = join(
        box(-62, 36, 81.55, 90, 143.5, 156.5),
        box(-59, -49, 88, 93.4, 109.8, 146),
        box(-63.9, -44.1, 87.5, 94, 95.9, 112.1),
        box(-40, -37, 71.2, 87.7, 101, 148.5),
        box(-46.8, -37, 71.2, 77.2, 99, 124.5),
    )
    reaction = minus(
        reaction,
        box(-28.8, 28.8, 79, 82.5, 140, 160),
        box(-63.5, -62.2, 93.5, 95, 99.65, 108.35),
        box(-45.85, -44.45, 93.5, 95, 99.65, 108.35),
        cyl("y", -54, 150, 80, 92, 4.02),
        cyl("y", -54, 150, 90, 94.36, 4.95),
        cyl("y", -54, 104, 85, 95, 2.24),
        hexagon("y", -54, 104, 89.45, 92.8, 7.25),
        cyl("z", -44, 74, 97, 126, 1.7),
        cyl("z", -44, 74, 98, 106, 2.05),
    )
    for x in (-31.8, 31.8):
        reaction = minus(reaction, cyl("y", x, 150, 79, 92, 1.64))
    part(
        "One-piece bearing saddle and captive nut shoe",
        reaction,
        "mount",
        process="print",
    )
    front = box(-36, 36, 40.5, 45.4, 145.2, 154.8)
    for x in (-31.8, 31.8):
        front = minus(
            front, cyl("y", x, 150, 39, 46, 1.65), hexagon("y", x, 150, 39, 42.3, 5.65)
        )
        part(
            f"Clamp tie {x:+.1f}",
            screw("y", x, 150, 38.0, 90.0, 1.5, 2.7, 3, 1),
            "metal",
        )
        part(
            f"Clamp locknut {x:+.1f}",
            minus(hexagon("y", x, 150, 39.2, 42.3, 5.5), cyl("y", x, 150, 38, 43, 1.4)),
            "metal",
        )
    part(
        "Rear jaw compliant backing",
        box(-26.6, 26.6, 81.55, 82.5, 144.4, 155.6),
        "rubber",
        process="print",
    )
    part("Front reaction jaw", front, "mount", process="print")
    part(
        "Front jaw soft face",
        box(-24, 24, 45.4, 46.5, 146.4, 153.6),
        "rubber",
        process="print",
    )
    part(
        "Oil-bronze 6 mm journal bush",
        ring("y", -54, 150, 81.7, 89.85, 4, 3.025),
        "bronze",
    )
    # Turn grip surface and journal from one piece. The outboard shoulder and screwed crank locate it axially.
    shaft = join(
        cyl("y", -54, 150, 76.9, 90.15, 3),
        cyl("y", -54, 150, 90.15, 94.35, 4.6),
        cyl("y", -54, 150, 94.35, 106.6, 7.98),
    )
    shaft = minus(
        shaft,
        box(-51.55, -49, 76.7, 81.5, 146, 154),
        cyl("y", -54, 150, 76.4, 82.8, 0.79),
    )
    part("Integral D shaft and 15.96 mm grip drum", shaft, "metal", "crank", "machine")
    crank = join(
        cyl("y", -54, 150, 77.1, 81.45, 5.1),
        cyl("y", -44, 150, 77.1, 80.5, 3.5),
        box(-54, -44, 77.1, 80.5, 147, 153),
    )
    bore = minus(cyl("y", -54, 150, 76, 82, 3.04), box(-51.51, -49, 75, 84, 146, 154))
    crank = minus(crank, bore, cyl("y", -44, 150, 76, 82, 0.8))
    part("Ten millimetre D crank", crank, "bronze", "crank", "machine")
    part(
        "D shaft end screw",
        screw("y", -54, 150, 76.9, 81.75, 1, 4, 1.8, -1),
        "metal",
        "crank",
    )
    part(
        "Crank shoulder pivot",
        minus(
            join(
                cyl("y", -44, 150, 72.2, 73.4, 2.3),
                cyl("y", -44, 150, 73.4, 77.1, 1.25),
                cyl("y", -44, 150, 77.1, 79.9, 1),
            ),
            box(-46.5, -41.5, 72.05, 72.76, 149.75, 150.25),
        ),
        "metal",
        "crank",
    )
    # Form two removable dogbones with running pivots, 0.1 mm long axial running allowance.
    link = join(
        cyl("y", -44, 150, 73.6, 76.3, 2.5),
        cyl("y", -44, 136, 73.6, 76.3, 2.5),
        box(-46, -42, 73.6, 76.3, 136, 150),
    )
    part(
        "Rear 14 mm link",
        minus(link, *[cyl("y", -44, z, 73, 77, 1.3) for z in (136, 150)]),
        "metal",
        "rlink",
        "machine",
    )
    rearhead = join(
        cyl("z", -44, 74, 108, 133.3, 1.4),
        box(-46.2, -41.8, 72.0, 73.5, 133, 138.25),
        box(-46.2, -41.8, 76.45, 77.95, 133, 138.25),
        box(-46.2, -41.8, 72, 77.95, 132.5, 133.28),
    )
    rearhead = minus(
        rearhead, cyl("y", -44, 136, 71, 79, 1.24), cyl("z", -44, 74, 107.8, 114, 0.425)
    )
    part(
        "Rear piston with fork and core socket", rearhead, "metal", "rslider", "machine"
    )
    part(
        "Rear piston cross pin",
        cyl("y", -44, 136, 71.8, 78.15, 1.23),
        "metal",
        "rslider",
    )
    part("Rear guide liner", ring("z", -44, 74, 106, 124.4, 1.69, 1.45), "bronze")
    part(
        "Rear housing ferrule",
        minus(
            join(
                cyl("z", -44, 74, 95.8, 105.9, 2.03),
                hexagon("z", -44, 74, 97.5, 98.95, 4.75),
            ),
            cyl("z", -44, 74, 95.7, 106, 0.47),
            cyl("z", -44, 74, 95.7, 100.2, 1.03),
            cyl("z", -44, 74, 100.55, 106, 1.45),
        ),
        "bronze",
    )
    # Split clamp rides with the condenser; it uses its upper cylindrical land above the iris lever.
    band = ring("z", 0, -32, 121.6, 124.8, 20, 16.97)
    band = join(
        band,
        box(-25, -16, -35.9, -28.1, 121.6, 124.8),
        box(16, 25, -35.9, -28.1, 121.6, 124.8),
    )
    for x in (-22.6, 22.6):
        band = minus(band, cyl("y", x, 123.2, -37, -27, 1.08))
        part(
            f"Band tie {x:+.1f}",
            screw("y", x, 123.2, -38.2, -28.1, 1, 1.8, 1.8, 1),
            "metal",
        )
        part(
            f"Band nut {x:+.1f}",
            minus(
                hexagon("y", x, 123.2, -37.6, -35.9, 4),
                cyl("y", x, 123.2, -38, -35, 0.85),
            ),
            "metal",
        )

    def around(shape):
        return shape.rotate((0, -32, 0), (0, -32, 1), -90)

    left = around(minus(band, box(-30, 30, -32.18, 5, 116, 135)))
    collar_crest = ring("z", 0, -32, 124.7, 126.4, 20, 16.97).intersect(
        box(-23, -12.8, -30.0, -13, 122, 128)
    )
    left = minus(join(left, collar_crest), box(-25, -13.4, -29.55, -15.5, 115, 123.53))
    part("Condenser collar front half", left, "mount", process="print")
    for key in [k for k in parts if k.startswith("Band ")]:
        sh, ma, tag, pr = parts[key]
        parts[key] = around(sh), ma, tag, pr
    right = around(minus(band, box(-30, 30, -70, -31.82, 116, 135)))
    holder = join(
        right,
        box(13, 18.0, -23.9, -20.4, 120.0, 124.0),
        box(16, 25.6, -23.9, -20.4, 120, 122.5),
        box(23.2, 25.8, -23.9, -20.4, 85.0, 122.5),
        box(23.2, 25.8, -22.8, -15.2, 85.0, 89),
        box(25.0, 27.5, -19.7, -15.2, 85.0, 89),
        box(26.5, 31.5, -19.85, 3, 84, 89),
    )
    holder = minus(
        holder, cyl("y", 29, 86.5, -25, 4, 1.52), cyl("y", 29, 86.5, -3, 4, 2.01)
    )
    part("Condenser collar with guided termination", holder, "mount", process="print")
    part("Front guide liner", ring("y", 29, 112.5, -19.8, -3.05, 1.51, 1.45), "bronze")
    part(
        "Front housing ferrule",
        minus(
            join(
                cyl("y", 29, 112.5, -2.95, 6.4, 2),
                hexagon("y", 29, 112.5, 3.05, 4.55, 4.75),
            ),
            cyl("y", 29, 112.5, -3, 6.6, 0.47),
            cyl("y", 29, 112.5, -3, 1.75, 1.45),
            cyl("y", 29, 112.5, 2.1, 6.6, 1.14),
        ),
        "bronze",
    )
    fore = join(
        cyl("y", 29, 112.5, -28.1, -6, 1.4), box(26.8, 31.2, -32.3, -27.7, 111.5, 113.5)
    )
    fore = minus(
        fore, cyl("z", 29, -30, 110, 114, 0.8), cyl("y", 29, 112.5, -10, -5.9, 0.425)
    )
    part("Front piston and threaded eye", fore, "metal", "fslider", "machine")
    link = join(
        cyl("z", 29, -30, 108.7, 110.8, 2.7),
        cyl("z", 29, -42, 108.7, 110.8, 2.7),
        box(27, 31, -42, -30, 108.7, 110.8),
    )
    part(
        "Front 12 mm link",
        minus(link, *[cyl("z", 29, y, 108, 112, 1.3) for y in (-30, -42)]),
        "metal",
        "flink",
        "machine",
    )
    for y, kin in ((-30, "fslider"), (-42, "lever")):
        screwbody = join(
            cyl("z", 29, y, 107.5, 108.55, 2.15),
            cyl("z", 29, y, 108.55, 111.46, 1.25),
            cyl("z", 29, y, 111.46, 113.1, 1),
        )
        part(
            f"Front shoulder pivot {y}",
            minus(screwbody, box(26.5, 31.5, y - 0.25, y + 0.25, 107.3, 108.02)),
            "metal",
            kin,
        )
    # Seat the donor 5.4-mm cap between a solid base and two cheeks. The lever enters at -X.
    ringtip = ring("z", 29, -42, 115, 119, 4.5, 2.71)
    # Remove the sector in which the original metal stem meets the cap.
    stem_dir = cq.Vector(-15, 8, 0).normalized()
    ringtip = minus(ringtip, cq.Solid.makeCylinder(1.56, 9, (30, -42, 117), stem_dir))
    tipbase = join(cyl("z", 29, -42, 91.46, 115.1, 3.05), ringtip)
    tipbase = minus(
        tipbase,
        cyl("z", 29, -42, 114.99, 115.18, 2.71),
        cyl("z", 29, -42, 91.3, 94.25, 0.8),
        cyl("x", -42, 117, 31.4, 35, 0.76),
    )
    part("Tip socket with lever-entry relief", tipbase, "bronze", "lever", "machine")
    part(
        "Tip radial clamp screw",
        screw("x", -42, 117, 31.68, 33.5, 0.8, 1.45, 1.1, 1),
        "metal",
        "lever",
    )
    for key in list(parts):
        shape, mat, tag, proc = parts[key]
        if key.startswith(("Condenser collar", "Band ")):
            parts[key] = (shape.translate((0, 0, 6)), mat, tag, proc)
        elif key.startswith(
            (
                "Front piston",
                "Front 12",
                "Front shoulder",
                "Front guide",
                "Front housing",
            )
        ):
            parts[key] = (shape.translate((0, 0, -20)), mat, tag, proc)
    # Removable tangent pins retain the housing ferrules in BOTH axial directions.
    # The bore axis stays outside the entire piston channel; the core remains continuous.
    for label, y, z, left, right, body, ferrule in (
        (
            "Rear",
            75.92,
            102.6,
            -46.8,
            -37,
            "One-piece bearing saddle and captive nut shoe",
            "Rear housing ferrule",
        ),
        (
            "Front",
            0.0,
            94.42,
            26.5,
            31.5,
            "Condenser collar with guided termination",
            "Front housing ferrule",
        ),
    ):
        tool = cyl("x", y, z, left - 0.2, right + 0.2, 0.405)
        for name in (body, ferrule):
            shape, mat, tag, proc = parts[name]
            parts[name] = (minus(shape, tool), mat, tag, proc)
        part(
            label + " housing lock pin",
            cyl("x", y, z, left + 0.06, right - 0.06, 0.4),
            "metal",
        )
    return parts


def main():
    emit()
    (P / "cad").mkdir(exist_ok=True)
    c = cq.Assembly("AX07 service linkage")
    manifest = {}
    with TemporaryDirectory() as tmp, ZipFile(
        P / "cad/parts.zip", "w", ZIP_DEFLATED
    ) as z:
        for i, (name, (s, mat, kin, process)) in enumerate(parts.items(), 1):
            stem = f"{i:02d}-{name}"
            path = Path(tmp) / (stem + ".stl")
            cq.exporters.export(s, str(path), tolerance=0.025, angularTolerance=0.10)
            z.write(path, path.name)
            c.add(s, name=stem)
            manifest[name] = dict(
                stl=path.name,
                material=mat,
                motion=kin,
                process=process,
                volume_mm3=s.Volume(),
            )
            if process in ("machine", "print"):
                sp = path.with_suffix(".step")
                cq.exporters.export(s, str(sp))
                z.write(sp, sp.name)
        z.writestr("parts.json", json.dumps(manifest, indent=2))
    c.save(str(P / "cad/AX07-linkage.step"))


if __name__ == "__main__":
    main()
