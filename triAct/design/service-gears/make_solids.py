"""Build editable industrial CAD, manufacturing outlines and STL derivatives in millimetres."""

from pathlib import Path
import hashlib
import json
import math
import cadquery as cq
from cadquery import Vector as V
from OCP.BRepCheck import BRepCheck_Analyzer
import ezdxf
import numpy as np
from tooth import PIN, IDLER, rotate

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
OUT.mkdir(exist_ok=True)


# Coordinates on each part drawing use the native cartridge Z datums.
def cyl(r, z0, z1, xy=(0, 0)):
    return cq.Solid.makeCylinder(r, z1 - z0, V(*xy, z0))


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def cross_cylinder(r, x0, x1, y=1.65, z=24.23):
    return cq.Solid.makeCylinder(r, x1 - x0, V(x0, y, z), V(1, 0, 0))


def rotate_to_x(shape, x, y=1.65, z=24.23):
    return shape.rotate((0, 0, 0), (0, 1, 0), 90).translate((x, y, z))


def edgeline(points):
    return cq.Wire.assembleEdges(
        [cq.Edge.makeLine(a, b) for a, b in zip(points, points[1:] + points[:1])]
    )


def body(gear, z, height, bore):
    edges = []
    for i in range(gear.teeth):
        ang = 2 * math.pi * i / gear.teeth
        for kind, p in gear.tooth(13):
            pts = [V(float(x), float(y), z) for x, y in rotate(p, ang)]
            if kind == "arc":
                edges.append(
                    cq.Edge.makeThreePointArc(pts[0], pts[len(pts) // 2], pts[-1])
                )
            else:
                edges.append(cq.Edge.makeSpline(pts, tol=1e-8))
    outline = cq.Wire.assembleEdges(edges)
    borewire = cq.Wire.makeCircle(bore, V(0, 0, z), V(0, 0, 1))
    return cq.Solid.extrudeLinear(outline, [borewire], V(0, 0, height))


def sector(inner, outer, a, b, z0, z1):
    def pt(r, deg):
        return V(r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)), z0)

    edges = [
        cq.Edge.makeThreePointArc(pt(outer, a), pt(outer, (a + b) / 2), pt(outer, b)),
        cq.Edge.makeLine(pt(outer, b), pt(inner, b)),
        cq.Edge.makeThreePointArc(pt(inner, b), pt(inner, (a + b) / 2), pt(inner, a)),
        cq.Edge.makeLine(pt(inner, a), pt(outer, a)),
    ]
    return cq.Solid.extrudeLinear(cq.Wire.assembleEdges(edges), [], V(0, 0, z1 - z0))


def thread(major, minor, pitchrad, length):
    """60-degree P0.25 RH trapezoidal thread. Kept separate from its smooth major dia."""
    p = 0.25
    theta0 = math.tau * (p / 4 + (pitchrad - minor) / math.sqrt(3)) / p
    theta1 = math.tau * (p / 4 - (major - pitchrad) / math.sqrt(3)) / p
    assert math.pi > theta0 > theta1 > 0
    edges = []
    for a, b, kind in [
        (-math.pi, -theta0, "root"),
        (-theta0, -theta1, "flank"),
        (-theta1, theta1, "crest"),
        (theta1, theta0, "flank"),
        (theta0, math.pi, "root"),
    ]:
        th = np.linspace(a, b, 17)
        rad = np.clip(
            pitchrad + math.sqrt(3) * (p / 4 - p * np.abs(th) / math.tau), minor, major
        )
        pts = [
            V(float(r * math.cos(t)), float(r * math.sin(t)), 0)
            for t, r in zip(th, rad)
        ]
        edges.append(
            cq.Edge.makeSpline(pts)
            if kind == "flank"
            else cq.Edge.makeThreePointArc(pts[0], pts[8], pts[-1])
        )
    wire = cq.Wire.assembleEdges(edges)
    return cq.Solid.extrudeLinearWithRotation(
        wire, [], V(0, 0, 0), V(0, 0, length), 360 * length / p
    )


def pinion():
    # Gear and clamping boss turned in a common setup, bore finished on that datum.
    gear = body(PIN, 25.45, 2.8, 0.755)
    hub = cyl(2.90, 23.20, 25.46).cut(cyl(0.755, 23, 26))
    blank = gear.fuse(hub).clean()
    # Fine-wire plunge from open OD. The half-depth cross relief frees the
    # clamping jaws from the gear web while retaining an integral rear bridge.
    blank = blank.cut(box(-0.11, 0.11, 0, 3.15, 23.0, 25.425))
    blank = blank.cut(box(-3.1, 3.1, -0.15, 3.2, 25.18, 25.43))
    blank = blank.cut(cross_cylinder(1.20, -4, -1.55))
    blank = blank.cut(cross_cylinder(0.675, -4, 0.115))
    # Same RH phase and lead as the standard screw. Thread extends through
    # far jaw without bottoming. The conventional 6H gauges govern production.
    female = rotate_to_x(thread(0.612, 0.479, 0.526, 2.75), -0.05)
    # The earlier .675 clearance hole already clears the thread cutter left of the slit.
    # -.05 differs from screw origin -1.55 by six exact pitches.
    blank = blank.cut(female).clean()
    return blank


def screw():
    shank = thread(0.592, 0.451, 0.511, 4)
    cham = cq.Solid.makeCone(0.592, 0.475, 0.12, V(0, 0, 3.88))
    shank = shank.intersect(cyl(0.60, 0, 3.881).fuse(cham))
    head = cyl(1.15, -0.8, 0).cut(box(-1.4, 1.4, -0.15, 0.15, -1.0, -0.5))
    return rotate_to_x(shank.fuse(head, cyl(0.42, -0.05, 0.05)).clean(), -1.55)


def idler():
    gear = body(IDLER, 26.0, 2.8, 3.012)
    for a in (0, 120, 240):
        gear = gear.fuse(sector(4.70, 5.60, a + 0.5, a + 59.5, 28.798, 30.15))
    return gear.clean()


def export(name, obj):
    obj = obj.fix()
    assert len(obj.Solids()) == 1 and BRepCheck_Analyzer(obj.wrapped).IsValid(), (
        name,
        len(obj.Solids()),
    )
    path = OUT / (name + ".step")
    cq.exporters.export(obj, str(path), exportType="STEP")
    loaded = cq.importers.importStep(str(path)).val()
    assert (
        len(loaded.Solids()) == 1
        and loaded.isValid()
        and abs(loaded.Volume() - obj.Volume()) < 0.001
    ), name
    obj.exportStl(str(OUT / (name + ".stl")), tolerance=0.002, angularTolerance=0.065)
    print(name, round(loaded.Volume(), 4), "mm3", flush=True)
    return dict(
        volume_mm3=loaded.Volume(),
        solids=1,
        step_reopened_valid=True,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def dxf(g, name):
    doc = ezdxf.new("R2010")
    doc.units = 4
    m = doc.modelspace()
    for layer in ("FINISHED_TOOTH", "PITCH_REFERENCE", "BORE_NOMINAL"):
        doc.layers.new(layer)
    m.add_lwpolyline(g.outline(81), close=True, dxfattribs={"layer": "FINISHED_TOOTH"})
    m.add_circle((0, 0), g.r, dxfattribs={"layer": "PITCH_REFERENCE"})
    m.add_circle(
        (0, 0), 0.755 if g.teeth == 17 else 3.012, dxfattribs={"layer": "BORE_NOMINAL"}
    )
    doc.saveas(OUT / (name + "-profile.dxf"))
    audit = ezdxf.readfile(OUT / (name + "-profile.dxf")).audit()
    assert not audit.errors


if __name__ == "__main__":
    results = {}
    for name, build in [
        ("17T-pinion", pinion),
        ("45T-idler", idler),
        ("DIN84-M1.2x4", screw),
    ]:
        print("Starting", name, flush=True)
        results[name] = export(name, build())
    for g, name in [(PIN, "17T"), (IDLER, "45T")]:
        dxf(g, name)
    (OUT / "step-check.json").write_text(json.dumps(results, indent=2) + "\n")
