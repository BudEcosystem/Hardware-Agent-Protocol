"""Two-card rack in installed millimetres. CadQuery STEP, print oriented STL and native mesh source."""

from pathlib import Path
import json
import math
import cadquery as cq
import numpy as np

P = Path(__file__).resolve().parent
CENTRES = (219.0, 233.0)
TOWERS = (211.0, 240.0)
ZTOP = 45.30


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0))


def cyl(x, y, z, r, h, d=(0, 0, 1)):
    return cq.Solid.makeCylinder(r, h, cq.Vector(x, y, z), cq.Vector(*d))


def prism(points, z, h):
    return (
        cq.Workplane("XY", origin=(0, 0, z)).polyline(points).close().extrude(h).val()
    )


def hexagon(x, y, z, af, h):
    rad = af / math.sqrt(3)
    return prism(
        [
            (
                x + rad * math.cos(math.radians(30 + 60 * i)),
                y + rad * math.sin(math.radians(30 + 60 * i)),
            )
            for i in range(6)
        ],
        z,
        h,
    )


def rounded(x0, x1, y0, y1, z0, z1, r):
    return (
        cq.Workplane("XY")
        .newObject([box(x0, x1, y0, y1, z0, z1)])
        .edges("|Z")
        .fillet(r)
        .val()
    )


def tongue(y):
    # Straight 6.2 mm saddle lies on the straight jacket at x338.8–345, before its fan-out.
    # Closed-loop strap is threaded through a horizontal tunnel below the still-jacketed cord.
    s = box(338.8, 345, y - 4.2, y + 4.2, 2.7, 31.35)
    s = s.cut(
        cyl(337.8, y, 32, 1.68, 8.2, (1, 0, 0)),
        box(337.8, 346, y - 1.69, y + 1.69, 32, 35),
    )
    return s.cut(box(340.2, 343.6, y - 4.8, y + 4.8, 27.25, 28.8))


def parts():
    base = rounded(334, 444, 207, 244, 0, 3.2, 3.2)
    # Solid lands remain under every board support, post, and anchor; only open bays are lightened.
    for xa, xb in ((348, 376), (386, 404), (414, 430)):
        base = base.cut(rounded(xa, xb, 212.5, 238.5, -1, 4.2, 3))
    for x in (340, 438.5):
        for y in (210.8, 240.2):
            base = base.cut(cyl(x, y, -1, 1.85, 5.2))
    for y in CENTRES:
        base = base.fuse(tongue(y))
    for x in (381.2, 435.6):
        rail = box(x - 2.5, x + 2.5, 212, 236, 3.0, 19.0)
        for y in CENTRES:
            front = y - 2
            rear = front - 1.6
            rail = rail.fuse(
                box(x - 2.5, x + 2.5, rear - 1.8, rear - 0.20, 18.9, 21.0),
                box(x - 2.5, x + 2.5, front + 0.20, front + 1.8, 18.9, 21.0),
            )
        base = base.fuse(rail)
    # Positive end faces resist plug insertion/removal independently of board-edge friction.
    for xa, xb in ((375.9, 378.25), (438.75, 441.1)):
        for y in CENTRES:
            base = base.fuse(box(xa, xb, y - 4.4, y - 0.60, 3.0, 22.2))
    # Leave a full socket-head/tool envelope at the front-right bench screw.
    # The original rail corner extended over this hole, outside the card datum.
    base = base.cut(box(435.35, 441.65, 207.65, 213.95, 3.2, 21.3))
    cap = rounded(405.5, 413.5, 207.4, 243.6, ZTOP, ZTOP + 3, 2.0)
    hardware = {}
    for y in CENTRES:
        for a, b in ((y - 5.35, y - 3.80), (y - 1.80, y - 0.25)):
            cap = cap.fuse(box(406.3, 412.7, a, b, 43.75, ZTOP + 0.1))
    for i, y in enumerate(TOWERS):
        tower = rounded(405.5, 413.5, y - 3.6, y + 3.6, 2.9, ZTOP, 1.6)
        tower = tower.cut(cyl(409.5, y, 37.7, 1.70, 9.2))
        # The keeper cheeks nest beside the tower crown. Leave clearance below the two screw seats.
        for lane in CENTRES:
            for a, b in ((lane - 5.35, lane - 3.80), (lane - 1.80, lane - 0.25)):
                tower = tower.cut(
                    box(406.08, 412.92, a - 0.22, b + 0.22, 43.52, ZTOP + 0.01)
                )
        # Side-load AF5.5 DIN 934; flat sides of the pocket restrain rotation.
        pocket = hexagon(409.5, y, 39.6, 5.83, 2.85)
        mouth = box(
            406.585,
            412.415,
            y - 4 if i == 0 else y,
            y if i == 0 else y + 4,
            39.6,
            42.45,
        )
        base = base.fuse(tower.cut(pocket, mouth))
        cap = cap.cut(cyl(409.5, y, ZTOP - 0.2, 1.70, 3.5))
        screw = (
            cyl(409.5, y, ZTOP - 7.0, 1.5, 10.0)
            .fuse(cyl(409.5, y, ZTOP + 3.0, 2.75, 3.0))
            .cut(hexagon(409.5, y, ZTOP + 4.5, 2.5, 1.7))
        )
        nut = hexagon(409.5, y, 40.05, 5.5, 2.40).cut(cyl(409.5, y, 39.95, 1.51, 2.6))
        hardware["M3x10_" + str(i + 1)] = screw
        hardware["M3nut_" + str(i + 1)] = nut
    # Route of a 2.5 × 1.0 nominal cable tie around each jacket and through its tunnel.
    # Rounded ties are represented by closed tunnel/wire envelopes; final tooth position is hand set.
    for i, y in enumerate(CENTRES):
        right = y + 5.25
        left = y - 5.25
        outer = (
            cq.Workplane("YZ", origin=(340.6, 0, 0))
            .moveTo(left, 27.42)
            .lineTo(right, 27.42)
            .lineTo(right, 31.9)
            .lineTo(y + 1.50, 34.55)
            .lineTo(y - 1.50, 34.55)
            .lineTo(left, 31.9)
            .close()
            .extrude(2.5)
            .val()
        )
        inner = (
            cq.Workplane("YZ", origin=(340.4, 0, 0))
            .moveTo(y - 4.25, 28.42)
            .lineTo(y + 4.25, 28.42)
            .lineTo(y + 4.25, 31.40)
            .lineTo(y + 1.5, 33.10)
            .lineTo(y + 0.80, 33.53)
            .lineTo(y - 0.80, 33.53)
            .lineTo(y - 1.5, 33.10)
            .lineTo(y - 4.25, 31.40)
            .close()
            .extrude(2.9)
            .val()
        )
        # Separate loop head sits outside the support on the operator-accessible Y side.
        tie = outer.cut(inner).fuse(
            box(339.8, 344.0, right - 0.2, right + 2.5, 27.35, 30.50)
        )
        hardware["tie_" + str(i + 1)] = tie
    return {"CR1_base": base.clean(), "CR2_keeper": cap.clean(), **hardware}


if __name__ == "__main__":
    directory = P / "cad"
    directory.mkdir(exist_ok=True)
    mesh = {}
    dims = {}
    for label, solid in parts().items():
        assert solid.isValid() and len(solid.Solids()) == 1, label
        verts, faces = solid.tessellate(0.04, 0.09)
        v = np.array([p.toTuple() for p in verts])
        mesh[label + "v"] = v
        mesh[label + "f"] = np.asarray(faces)
        dims[label] = {
            "lo_mm": v.min(axis=0).tolist(),
            "hi_mm": v.max(axis=0).tolist(),
            "solid_mm3": solid.Volume(),
        }
        if label.startswith("CR"):
            cq.exporters.export(solid, str(directory / (label + ".step")))
            printpart = (
                solid
                if label == "CR1_base"
                else solid.rotate((0, 0, 0), (1, 0, 0), 180)
            )
            bb = printpart.BoundingBox()
            printpart = printpart.translate((-bb.xmin, -bb.ymin, -bb.zmin))
            cq.exporters.export(
                printpart,
                str(directory / (label + ".stl")),
                tolerance=0.035,
                angularTolerance=0.08,
            )
    np.savez_compressed(directory / "meshes.npz", **mesh)
    (directory / "dimensions.json").write_text(json.dumps(dims, indent=2) + "\n")
