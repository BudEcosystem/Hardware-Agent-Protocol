"""Native millimetre solids for removable rail shoe, surveyed lands and bench camera support."""

import json, sys
from pathlib import Path
import numpy as np
import cadquery as cq

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[2]))
from triAct.stage_datum.layout import EYE, AIM, FIXED
from cadquery import Vector as V

out = P / "cad"
out.mkdir(exist_ok=True)
parts = {}


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, V(x, y, z))


def rod(a, b, r):
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = b - a
    return cq.Solid.makeCylinder(r, float(np.linalg.norm(d)), V(*a), V(*d))


def part(name, solid, material, group):
    assert solid.isValid() and solid.Volume() > 0, name
    parts[name] = (solid, material, group)


def cap(name, xy, z, group):
    x, y = xy
    part(name, box(x - 3.85, y - 3.85, z - 1.15, 7.70, 7.70, 0.90), "metal", group)


for i, (x, y) in FIXED.items():
    foot = {"37": (20.0, -81.0), "21": (56.0, 25.0)}.get(i, (x, y))
    upright = rod((*foot, 155.13), (*foot, 171.85), 1.80).fuse(
        rod((*foot, 155.13), (*foot, 156.23), 2.95)
    )
    if i in ("21", "37"):
        upright = upright.fuse(rod((*foot, 171.65), (x, y, 171.65), 1.05))
    part(
        "Fixed " + i + " surveyed standoff",
        upright.fuse(box(x - 3.85, y - 3.85, 171.85, 7.70, 7.70, 0.90)).clean(),
        "metal",
        "fixed",
    )
    part(
        "Fixed " + i + " structural bondline",
        rod((*foot, 155), (*foot, 155.13), 2.95),
        "rubber",
        "fixed",
    )
# Drop-on end shoe has no rear wall below the moving vernier's underside and keys on its right end.
shoe = (
    box(45.75, -5.65, 155.87, 7.05, 4.48, 0.655)
    .fuse(
        box(45.75, -5.65, 156.51, 7.05, 0.62, 3.79),
        box(45.75, -5.65, 157.96, 7.05, 4.48, 2.34),
        box(51.50, -5.65, 156.51, 1.30, 4.48, 1.47),
        box(45.75, -2.3, 158.10, 2.9, 3.25, 2.2),
        rod((47.05, -0.22, 160.2), (47.05, -0.22, 171.86), 1.20),
        box(41.65, -4.85, 171.85, 16.7, 7.70, 0.90),
    )
    .clean()
)
for x in (47.0, 49.75):
    shoe = shoe.cut(rod((x, -3.35, 157.90), (x, -3.35, 160.50), 0.66))
    screw = rod((x, -3.35, 157.675), (x, -3.35, 161.675), 0.8)
    hexagon = (
        cq.Workplane("XY", origin=(x, -3.35, 160.80))
        .polygon(6, 0.7 / np.cos(np.pi / 6))
        .extrude(1.10)
        .val()
    )
    part(f"M1.6 flat tip clamp screw {x}", screw.cut(hexagon), "metal", "moving")
part("Rail end shoe and paired mark mast", shoe, "frame", "moving")
# Single camera paddle mounted with the enrolled commercial M2 board bolt pattern.
eye = np.array(EYE, float)
n = np.array(AIM, float) - eye
n /= np.linalg.norm(n)
u = np.cross(n, [0.0, 0.0, 1.0])
u /= np.linalg.norm(u)
v = np.cross(n, u)
loc = cq.Plane(V(*eye), V(*u), V(*n)).location
pad = box(-22.3, -3.9, -8.55, 55.3, 7.8, 2.33)
for x in (-19.6, 30.6):
    pad = pad.cut(rod((x, -2.1, -9), (x, -2.1, -5.5), 1.03))
mount = pad.located(loc)
pivot = eye - 8.5 * n
# Rigid one-piece bent-welded bracket, two M5 bench screws. Do not rely on the adjacent printed hub.
mast = (147.0, 20.0, 0.0)
base = box(mast[0] - 12, mast[1] - 18, 0, 24, 36, 4)
for y in (-12, 12):
    base = base.cut(rod((mast[0], mast[1] + y, -1), (mast[0], mast[1] + y, 5), 2.75))
leg = rod((*mast[:2], 3.9), (*mast[:2], pivot[2]), 3.0)
boom = rod((*mast[:2], pivot[2] - 1), pivot, 3.0)
part(
    "Bolted pedestal and camera paddle",
    base.fuse(leg, boom, mount).clean(),
    "frame",
    "fixed",
)
for y in (-12, 12):
    part(
        f"Bench M5 socket screw {y}",
        rod((mast[0], mast[1] + y, -8), (mast[0], mast[1] + y, 4), 2.5).fuse(
            rod((mast[0], mast[1] + y, 4), (mast[0], mast[1] + y, 8.5), 4.25)
        ),
        "metal",
        "fixed",
    )
# Integral manufacturable cable path with circular bends and two openable cushioned P clips.
boot = eye - 37 * u - 3.90 * n
route = np.array(
    [
        boot,
        boot - 17.0 * u,
        (151.8, -33.0, 227.45),
        (151.8, 20.0, 227.45),
        (151.8, 20.0, 21.0),
        (151.8, 51.0, 2.0),
        (151.8, 84.0, 2.0),
    ]
)
segments = []
current = route[0]
for j in range(1, len(route) - 1):
    a, b, c = route[j - 1 : j + 2]
    v1 = (b - a) / np.linalg.norm(b - a)
    v2 = (c - b) / np.linalg.norm(c - b)
    theta = np.arccos(v1 @ v2)
    radius = 8.0
    trim = radius * np.tan(theta / 2)
    entry = b - trim * v1
    exit = b + trim * v2
    center = entry + radius * (v2 - v1 * (v1 @ v2)) / np.sin(theta)
    half = (entry - center) + (exit - center)
    middle = center + radius * half / np.linalg.norm(half)
    segments.extend(
        (
            cq.Edge.makeLine(V(*current), V(*entry)),
            cq.Edge.makeThreePointArc(V(*entry), V(*middle), V(*exit)),
        )
    )
    current = exit
segments.append(cq.Edge.makeLine(V(*current), V(*route[-1])))
path = cq.Wire.assembleEdges(segments)
profile = cq.Wire.makeCircle(1.45, V(*boot), V(*(-u)))
part(
    "Dedicated UVC jacket to service plug",
    cq.Solid.sweep(profile, [], path),
    "rubber",
    "fixed",
)
for z in (47.0, 200.0):
    # Screwless releasable 2.5-mm tie encircles post and cable as a single bundle.
    def wrap(offset):
        theta = np.linspace(0, 2 * np.pi, 81)[:-1]
        directions = np.column_stack((np.cos(theta), np.sin(theta)))
        outline = []
        for normal in directions:
            cx, rr = max(
                ((147.0, 3.0), (151.8, 1.45)), key=lambda a: a[0] * normal[0] + a[1]
            )
            outline.append(tuple(np.array([cx, 20.0]) + normal * (rr + offset)))
        return (
            cq.Workplane("XY", origin=(0, 0, z))
            .polyline(outline)
            .close()
            .extrude(2.50)
            .val()
        )

    tie = wrap(0.48).cut(wrap(-0.025))
    part("Pedestal cable tie at " + str(z), tie, "rubber", "fixed")
part(
    "Dedicated host USB-A moulded grip",
    box(146.0, 84.0, 0.25, 11.6, 17.3, 5.2),
    "black",
    "fixed",
)
part(
    "Host USB-A plug envelope",
    box(145.80, 101.3, 0.95, 12.0, 11.5, 4.5),
    "metal",
    "fixed",
)
mat_names = (
    "frame",
    "metal",
    "rubber",
    "pcb",
    "black",
    "glass",
    "white",
    "light",
    "ink",
    "paper",
)
# Source world meshes transformed rigidly from the previous pair's measured board envelope.
old = P.parent / "distal-reader/cad"
sys.path.insert(0, str(old.parent))
from geometry import uvw

e0, u0, v0, n0 = uvw("beam")
R = np.column_stack((u, v, n)) @ np.array([u0, v0, n0])
rows = []
ds = {}
ass = cq.Assembly()
for i, (name, (s, mat, g)) in enumerate(parts.items()):
    vs, fs = s.tessellate(0.045, 0.08)
    ds[f"v{i}"] = np.array([o.toTuple() for o in vs])
    ds[f"f{i}"] = np.asarray(fs, int)
    rows.append(dict(name=name, material=mat, group=g))
    ass.add(s, name=name)
with np.load(old / "geometry.npz") as src:
    for j in [21, 22, 23, 24, 25, 27, 28, 29, 30]:
        r = json.loads((old / "manifest.json").read_text())[j]
        i = len(rows)
        ds[f"v{i}"] = (src[f"{j}v"] - e0) @ R.T + eye
        ds[f"f{i}"] = src[f"{j}f"]
        rows.append(
            dict(name=r["name"].split(" | ")[1], material=r["material"], group="fixed")
        )
np.savez_compressed(out / "meshes.npz", **ds)
(out / "parts.json").write_text(json.dumps(rows, indent=2) + "\n")
ass.save(str(out / "Stage datum fittings.step"))
