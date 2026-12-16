"""Build two interchangeable microscope dummy dials and a common reader mounting fixture."""

import csv
from hashlib import sha256
import json
import re
from itertools import combinations, product
from pathlib import Path

import cadquery as cq
import numpy as np

from chd_reader_target_field import sweep, bz, quadrature_bz

HERE = Path(__file__).resolve().parent
OUT = HERE / "generated/post-mount/reader-target-fixture"
HEAD = HERE.parents[2] / "triAct/electronics/rotor-reader"
TERMINAL = HERE / "workcell/direct_access/transmission/terminal/mechanical"
V = cq.Vector


def box(x1, x2, y1, y2, z1, z2):
    return cq.Solid.makeBox(x2 - x1, y2 - y1, z2 - z1, V(x1, y1, z1))


def cyl(x, y, r, z1, z2):
    return cq.Solid.makeCylinder(r, z2 - z1, V(x, y, z1))


def across(r, length, z):
    return cq.Solid.makeCylinder(r, length, V(-length / 2, 0, z), V(1, 0, 0))


def plate_screw(x, y, r, head, base, length, head_h, up=False):
    if up:
        return (
            cyl(x, y, r, base, base + length)
            .fuse(cyl(x, y, head, base - head_h, base))
            .clean()
        )
    return (
        cyl(x, y, r, base - length, base)
        .fuse(cyl(x, y, head, base, base + head_h))
        .clean()
    )


def fixture():
    # Hall projection at XY zero. PCB component-side laminate is Z zero.
    geometry = json.loads((HEAD / "review/geometry.json").read_bytes())
    geom = geometry["components"]
    order = (
        HERE / "generated/post-mount/electrical-build/rotor-head/assembly-positions.csv"
    )
    xy = {
        r["Ref"]: (float(r["PosX"]) - 104.2, float(r["PosY"]) + 105.0)
        for r in csv.DictReader(order.open())
    }
    assert all(
        np.allclose(xy[k], np.array(v["center_xyz_mm"][:2]) + [15.5, 0])
        for k, v in geom.items()
    )
    pcb = (HEAD / "rotor-head.kicad_pcb").read_text()
    assert pcb == order.with_name("rotor-head.kicad_pcb").read_text()
    outline = [
        block
        for block in pcb.split("(gr_line")[1:]
        if '(layer "Edge.Cuts")' in block.split("(uuid")[0]
    ]
    corners = {
        tuple(map(float, point))
        for block in outline
        for point in re.findall(
            r"\((?:start|end) ([.0-9]+) ([.0-9]+)\)", block.split("(stroke")[0]
        )
    }
    assert (
        corners == set(product((100, 107.7), (100, 112.48)))
        and "(thickness 0.6)" in pcb
    )
    board = box(-4.20, 3.50, -7.48, 5, -0.60, 0)
    parts = {"pcb": board}
    for k, c in geom.items():
        if c["bounds_xyz_mm"]:
            x, y = xy[k]
            dx, dy, h = c["bounds_xyz_mm"]
            parts[k] = box(x - dx / 2, x + dx / 2, y - dy / 2, y + dy / 2, 0, h)
    for i, pad in geom["J1"]["pads"].items():
        x, y = np.array(pad["xy_mm"]) + [15.5, 0]
        parts["lead-" + i] = cq.Solid.makeCylinder(
            0.50, 17 - y, V(x, y, 0.50), V(0, 1, 0)
        )
    base = box(-28, 28, -21, 21, -6.6, 0.12)
    base = base.cut(
        box(-4.21, 3.51, -7.49, 5.01, -0.60, 1), box(-3.40, 3.40, 4.9, 22, -0.60, 1)
    )
    for x, y in product((-4.21, 3.51), (-7.49, 5.01)):
        base = base.cut(cyl(x, y, 0.4, -0.60, 1))
    for x, y in product((-23, 23), (-16, 16)):
        base = base.cut(cyl(x, y, 2.25, -7, 1))
    keeper = box(-9.2, 8.50, -10.2, -8.2, 0.12, 1.72)
    for side, x, screw in ((-1, -4.2, -7.2), (1, 3.5, 6.5)):
        near = x - 0.55 * side
        far = screw + 2 * side
        keeper = keeper.fuse(
            box(*sorted([screw - 2, screw + 2]), -9.2, 3.65, 0.12, 1.72),
            box(*sorted([near, far]), -4.6, -3.1, 0.12, 1.72),
            box(*sorted([near, far]), 2.9, 3.65, 0.12, 1.72),
        )
        for y in (-3.75, 3.28):
            edge = x - 0.27 * side
            keeper = keeper.fuse(
                box(edge - 0.22, edge + 0.22, y - 0.30, y + 0.30, 0.02, 0.121)
            )
        keeper = keeper.cut(cyl(screw, -4.2, 1.12, 0, 2))
        base = base.cut(cyl(screw, -4.2, 1.0, -5.4, 0.2))
        parts["keeper-screw-" + str(side)] = plate_screw(
            screw, -4.2, 1, 1.9, 1.72, 6, 2
        )
    bridge = box(-21, 21, -6, 6, 10, 22).cut(cyl(0, 0, 4.0085, 9, 23))
    for side in (-1, 1):
        x = 16 * side
        bridge = bridge.fuse(box(x - 5, x + 5, -7, 7, 0.12, 10.01))
        base = base.cut(cyl(x, -2.5, 1.65, -7, 1), cyl(x, -2.5, 2.90, -7, -3.40))
        bridge = bridge.cut(cyl(x, -2.5, 1.5, 0.10, 9.5))
        parts["bridge-screw-" + str(side)] = plate_screw(
            x, -2.5, 1.5, 2.75, -3.40, 12, 3, up=True
        )
        base = base.cut(cyl(x, 3.5, 1.0, -3.90, 1))
        loc = cyl(x, 3.5, 1.01, 0.1, 4.55)
        if side == 1:  # Slot on the second pin relieves spacing along the line of pins.
            loc = loc.fuse(
                cyl(x - 0.20, 3.5, 1.01, 0.10, 4.55),
                cyl(x + 0.20, 3.5, 1.01, 0.10, 4.55),
                box(x - 0.20, x + 0.20, 2.49, 4.51, 0.10, 4.55),
            )
        bridge = bridge.cut(loc)
        parts["locating-pin-" + str(side)] = cyl(x, 3.5, 1, -3.88, 4.12)
    parts.update(
        base=base.clean(),
        keeper=keeper.clean(),
        bridge=bridge.clean(),
        **{
            "thrust-washer": cyl(0, 0, 6, 9.439, 9.989).cut(cyl(0, 0, 4.10, 9.4, 10)),
            "retaining-pin": across(0.75, 10.8, 8.68),
        },
    )
    return parts


def rotor(radius):
    floor = 2.24
    width = 3.180
    shoulder = 22.02
    pocket = box(-width / 2, width / 2, -width / 2, width / 2, floor - 0.01, 5.50)
    for x, y in product((-width / 2, width / 2), repeat=2):
        pocket = pocket.fuse(cyl(x, y, 0.32, floor - 0.01, 5.50))
    shaft = (
        cyl(0, 0, 4, floor, shoulder)
        .fuse(cyl(0, 0, radius, shoulder, 35))
        .cut(
            pocket,
            across(0.75, 12, 8.68),
            box(radius - 0.18, radius + 0.1, -0.12, 0.12, 22.7, 26.2),
        )
    )
    cap = cyl(0, 0, 3.75, 1.44, floor)
    parts = {
        "magnet": box(-1.5875, 1.5875, -1.5875, 1.5875, floor, 5.415),
        "packing-shim": box(-1.55, 1.55, -1.55, 1.55, 5.415, 5.50),
    }
    for side in (-1, 1):
        x = 2.42 * side
        shaft = shaft.cut(cyl(x, 0, 0.60, floor - 0.01, 6.0))
        # Countersunk screws are flush on the sensor side, pointing up.
        cs = cq.Solid.makeCone(1.20, 0.60, 0.60, V(x, 0, 1.44))
        cap = cap.cut(cs, cyl(x, 0, 0.68, 1.42, 2.3))
        parts["cover-screw-" + str(side)] = cs.fuse(cyl(x, 0, 0.60, 2.04, 5.44)).clean()
    return dict(parts, spindle=shaft.clean(), **{"target-cover": cap.clean()})


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    common = fixture()
    reports = {}
    for name, r in (("small", 8.0), ("focus", 18.55)):
        parts = dict(common, **rotor(r))
        # Installed liner envelope uses matched surfaces. The metal cup is the original STEP.
        parts["terminal-cup"] = (
            cq.importers.importStep(str(TERMINAL / f"cup-{name}.step"))
            .val()
            .translate((0, 0, 35))
        )
        parts["liner-envelope"] = cyl(0, 0, r + 1, 27, 35).cut(cyl(0, 0, r, 26, 36))
        asm = cq.Assembly(name=name + "-dial-reader")
        for k, solid in parts.items():
            assert len(solid.Solids()) == 1 and solid.isValid(), k
            col = (
                (0.15, 0.42, 0.49)
                if k in ("bridge", "base", "keeper")
                else (0.28, 0.51, 0.30)
                if k == "pcb"
                else (0.82, 0.65, 0.42)
                if k in ("spindle", "target-cover")
                else (0.62, 0.62, 0.65)
            )
            asm.add(solid, name=k, color=cq.Color(*col))
        step = OUT / f"{name}-dial-assembly.step"
        asm.save(str(step))
        assert sum(len(s.Solids()) for s, *_ in cq.Assembly.load(str(step))) == len(
            parts
        )
        hits = {}
        for (k, a), (j, b) in combinations(parts.items(), 2):
            if a.distance(b) < 1e-6:
                v = sum(o.Volume() for o in a.intersect(b).Solids())
                if v > 1e-5:
                    hits[k + "/" + j] = v
        assert not hits, hits
        # Disk sweeps conservatively enclose the irregular target and the drive cup.
        # Exclude sliding bearing, axial stop, and intended capture interfaces.
        low = -0.02
        high = 10 - (8.68 + 0.75) - 0.55
        disk = cyl(0, 0, 3.75, 1.44 + low, 2.24 + high)
        sweep_parts = [
            "pcb",
            "U1",
            "U2",
            "C1",
            "C2",
            "C3",
            "keeper",
            "base",
            *[k for k in parts if k.startswith("lead-")],
        ]
        clear = {k: disk.distance(parts[k]) for k in sweep_parts}
        assert min(clear.values()) > 0.30
        cup_sweep = cyl(0, 0, r + 3.30, 27 + low, 46.5 + high)
        envelope = disk.fuse(
            cyl(0, 0, 4, 2.24 + low, 22.02 + high),
            cyl(0, 0, 5.46, 8.68 - 0.75 + low, 8.68 + 0.75 + high),
            cyl(0, 0, r, 22.02 + low, 35 + high),
            cup_sweep,
        )
        fixed_clearance = {}
        for label, solid in common.items():
            if label in ("retaining-pin", "thrust-washer"):
                continue
            fixed_clearance[label] = envelope.distance(solid)
            if fixed_clearance[label] < 1e-6:
                assert (
                    sum(p.Volume() for p in envelope.intersect(solid).Solids()) < 1e-6
                ), label
        reports[name] = dict(
            continuous_swept_gaps_mm=fixed_clearance,
            solid_count=len(parts),
            interferences_mm3=hits,
            min_target_to_head_mm=clear["U1"],
            swept_target_clearance_mm=clear,
            cup_to_bridge_sweep_mm=cup_sweep.distance(parts["bridge"]),
            signed_float_limits_mm=[low, high],
            dial_diameter_mm=2 * r,
        )
        export_names = ["spindle", "terminal-cup"]
        if name == "small":
            export_names += [
                "base",
                "keeper",
                "bridge",
                "target-cover",
                "packing-shim",
                "thrust-washer",
                "retaining-pin",
            ]
        for k in export_names:
            stem = name + "-" + k if k in ("spindle", "terminal-cup") else k
            cq.exporters.export(parts[k], str(OUT / (stem + ".step")))
            if k in ("base", "keeper", "bridge", "spindle"):
                cq.exporters.export(
                    parts[k],
                    str(OUT / (stem + "-fit.stl")),
                    tolerance=0.03,
                    angularTolerance=0.15,
                )
    sch = HEAD / "rotor-head.kicad_pcb"
    reports["pcb_sha256"] = sha256(sch.read_bytes()).hexdigest()
    magnet = []
    for size, dz, dx, dy in product(
        (3.075, 3.175, 3.275), (-0.23, 0, 0.23), (-0.25, 0, 0.25), (-0.25, 0, 0.25)
    ):
        for die, z in (("lower", 0.233), ("upper", 0.581)):
            gap = 2.24 - z + dz
            amp, error = sweep(gap, size, (dx, dy))
            nominal = sweep(2.24 - z)[1]
            magnet.append(
                [
                    die,
                    size,
                    dz,
                    dx,
                    dy,
                    float(amp.min()),
                    float(amp.max()),
                    float(np.abs(error).max()),
                    float(np.max(abs(error - nominal))),
                ]
            )
    with (OUT / "field-sensitivity.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "die",
                "cube mm",
                "axial offset mm",
                "X eccentricity mm",
                "Y eccentricity mm",
                "min amplitude mT",
                "max amplitude mT",
                "max intrinsic error deg",
                "max residual with nominal calibration deg",
            ]
        )
        w.writerows(magnet)
    for pt in ((1, 0.2, -3.6), (-0.35, 1.02, -2.8)):
        assert abs(bz(*pt) - quadrature_bz(*pt, 3.175, 1.30)) < 1e-10
    reports["field"] = dict(
        cases=len(magnet),
        min_mT=min(row[5] for row in magnet),
        max_mT=max(row[6] for row in magnet),
        max_change_deg=max(row[8] for row in magnet),
    )
    (OUT / "fit-and-field.json").write_text(json.dumps(reports, indent=2) + "\n")
    print(reports["field"])


if __name__ == "__main__":
    build()
