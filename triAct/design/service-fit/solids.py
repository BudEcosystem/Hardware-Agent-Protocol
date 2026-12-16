"""Low-play retrofit solids in the released cartridge coordinates. All dimensions are mm."""

import hashlib, json, math, sys
from pathlib import Path
import cadquery as cq
import numpy as np

P = Path(__file__).resolve().parent
BASE = P.parent / "service-spindle"
sys.path.insert(0, str(BASE))
import parts as old
from parts import arc, box, cyl, dform, hexagon, lathe, polar, ypin
from cadquery import Vector as V
from cadquery import exporters

AF = 15.440
DOG_START = 60.60
SHIFT = 0.50


def DD(r, a, lo, hi):
    return dform(r, a, lo, hi).cut(box(-r - 1, -a, -r - 1, r + 1, lo - 0.1, hi + 0.1))


def hexwire(across_flats, z):
    r = across_flats / math.sqrt(3)
    return cq.Wire.makePolygon(
        [
            V(r * math.cos(i * math.pi / 3), r * math.sin(i * math.pi / 3), z)
            for i in range(6)
        ],
        close=True,
    )


def spindle():
    s = old.spindle()
    # Front entry taper and a turned relief across each of the six socket corners.
    lead = cq.Solid.makeLoft([hexwire(15.15, 16.25), hexwire(AF, 16.45)], ruled=True)
    nose = (
        hexagon(AF / math.sqrt(3), 16.45, 18.59)
        .fuse(lead)
        .intersect(cyl(8.858, 16.24, 18.6))
    )
    s = s.fuse(nose, dform(2.199, 1.700, 49.59, 50.10).cut(cyl(1.0, 49.58, 50.20)))
    s = s.cut(
        box(-4, -2.320, -4, 4, 28.87, 36.855), box(-3, -1.700, -3, 3, 36.85, 50.2)
    )
    return s.clean()


def arcwire(lo, hi, z):
    def pt(r, t):
        return V(r * math.cos(math.radians(t)), r * math.sin(math.radians(t)), z)

    a, b = 4.61, 5.55
    m = (lo + hi) / 2
    return cq.Wire.assembleEdges(
        [
            cq.Edge.makeThreePointArc(pt(b, lo), pt(b, m), pt(b, hi)),
            cq.Edge.makeLine(pt(b, hi), pt(a, hi)),
            cq.Edge.makeThreePointArc(pt(a, hi), pt(a, m), pt(a, lo)),
            cq.Edge.makeLine(pt(a, lo), pt(b, lo)),
        ]
    )


def collar():
    s = lathe(
        [
            (0, 30.26),
            (5.6, 30.26),
            (5.6, 30.77),
            (4.78, 30.77),
            (4.78, 31.16),
            (3.9, 31.16),
            (3.9, 33.00),
            (4.78, 33),
            (4.78, 34.06),
            (0, 34.06),
        ]
    )
    for phase in (0, 120, 240):
        a, b = phase + DOG_START, phase + 180 - DOG_START
        lead = cq.Solid.makeLoft(
            [arcwire(a + 2.0, b - 2.0, 28.95), arcwire(a, b, 29.17)], ruled=True
        )
        s = s.fuse(lead, arc(4.61, 5.55, a, b, 29.17, 30.30))
    return s.cut(DD(3.0085, 2.334, 28.0, 35.0)).clean()


def sleeve():
    s = lathe(
        [
            (0, 36.85),
            (2.85, 36.85),
            (2.85, 37.85),
            (7.30, 37.85),
            (7.30, 38.50),
            (2.85, 38.50),
            (2.85, 42.95),
            (3.55, 42.95),
            (3.55, 43.43),
            (3.0, 43.43),
            (3.0, 47.26),
            (0, 47.26),
        ]
    )
    return s.cut(DD(2.216, 1.716, 36.0, 48.0)).clean()


def wheel():
    # Pocket clears the raised upper keeper. The outer gripping and index surfaces stay registered.
    s = lathe(
        [
            (0, 47.43),
            (3.55, 47.43),
            (3.55, 48.90),
            (9.15, 48.90),
            (9.85, 48.20),
            (17.70, 48.20),
            (18.90, 47.95),
            (19.52, 48.20),
            (19.78, 48.72),
            (19.78, 49.20),
            (20.03, 49.85),
            (20.03, 52.05),
            (19.82, 52.58),
            (19.0, 53.0),
            (18.55, 53.29),
            (17.8, 53.32),
            (17.08, 53.18),
            (16.56, 52.94),
            (15.3, 52.65),
            (14, 52.57),
            (0, 52.57),
        ]
    )
    return (
        s.cut(*[cyl(0.56, 49.0, 52.64, *polar(20.33, 5 * i)) for i in range(72)])
        .cut(DD(2.220, 1.716, 46.9, 50.40), cyl(3.40, 50.40, 54.0))
        .clean()
    )


def upper_bridge():
    donor = old.bridge(True)
    hub = donor.intersect(cyl(8.7, 42.47, 47.17)).translate((0, 0, SHIFT))
    # Preserve the board tower, locating pilots and arm thickness at all three fixing centers.
    beams = []
    for a, (x, y) in zip(old.ANGLES, old.POSTS):
        arm = box(0, math.hypot(x, y), -2.17, 2.17, 43.05, 45.15).rotate(
            (0, 0, 0), (0, 0, 1), a
        )
        beams.append(arm.fuse(cyl(2.17, 43.05, 45.15, x, y)))
    arms = donor.intersect(beams[0].fuse(*beams[1:])).cut(cyl(8.15, 42.4, 47.2))
    return hub.fuse(arms).clean()


make = {
    "01 Integral output spindle": spindle,
    "02 Sliding D dog collar": collar,
    "04 Keyed encoder and upper journal": sleeve,
    "05 D-bore handwheel": wheel,
    "07 Floating upper bearing bridge": upper_bridge,
}


def shift_part(n):
    return n == "09 Upper keeper plate" or n.startswith(
        ("floating ", "upper plate M1.4x3", "Wheel load washer", "Wheel M2x6")
    )


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(scratch):
    scratch.mkdir(exist_ok=True, parents=True)
    cad = P / "cad"
    meta = {}
    mesh = {}
    full = cq.Assembly(name="Low_play_service_transmission")
    registered = old.build()
    for i, (n, (s, mat, group, custom)) in enumerate(registered.items()):
        changed = n in make
        if changed:
            s = make[n]()
        elif shift_part(n):
            s = s.translate((0, 0, SHIFT))
        if changed:
            assert s.isValid() and len(s.Solids()) == 1, (n, len(s.Solids()))
            path = cad / (n + ".step")
            exporters.export(s, str(path))
            read = cq.importers.importStep(str(path)).val()
            assert (
                read.isValid()
                and len(read.Solids()) == 1
                and abs(s.Volume() - read.Volume()) < 0.002
            )
            v, f = s.tessellate(0.003, 0.045)
            mesh[str(i) + "v"] = np.array([p.toTuple() for p in v])
            mesh[str(i) + "f"] = np.array(f)
        meta[n] = dict(
            key=i,
            changed=changed,
            delta_z=SHIFT if shift_part(n) else 0.0,
            volume_mm3=s.Volume(),
        )
        full.add(s, name=n)
    for name in ["17T-pinion", "45T-idler", "DIN84-M1.2x4"]:
        # Gear source STP components are in production local coordinates. Their installed transforms match build.py.
        s = cq.importers.importStep(
            str(P.parent / "service-gears/review" / (name + ".step"))
        ).val()
        if name == "17T-pinion":
            s = s.translate((-15.5, 0, 0))
        elif name == "DIN84-M1.2x4":
            s = s.translate((-15.5, 0, 0))
        full.add(s, name=name)
    assembly = cad / "Low-play transmission.step"
    full.save(str(assembly))
    r = cq.importers.importStep(str(assembly)).val()
    assert r.isValid() and len(r.Solids()) == 45
    np.savez_compressed(scratch / "solids.npz", **mesh)
    (P / "review/cad.json").write_text(
        json.dumps(
            dict(
                part_map=meta,
                step={q.name: sha(q) for q in cad.glob("*.step")},
                reimported_assembly_solid_count=45,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
