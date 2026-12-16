"""Generate the TA90 vertical-spindle added-inertia fixture and verify all three stations."""

import argparse
import json
import math
from pathlib import Path

import cadquery as cq

from cad import AL, STEEL, bolt_circle, clock_pin, disc, joint
from coupon_fixture import intersections
from kit import BOLT_R, JOINT_MM, KEY_R, PILOT_R, ROOT

OUT = ROOT / "generated/inertia-bench"
RADII = (90, 205, 305)


def parts():
    bar = cq.Solid.makeBox(690, 96, 14, cq.Vector(-345, -48, 0))
    bar = bar.cut(disc(9, -1, 16), disc(PILOT_R + 0.04, -1, 3.25))
    bar = bolt_circle(bar, -1, 5.5, KEY_R, 2.01, 4, 0)
    bar = bolt_circle(bar, -1, 16, BOLT_R, 3.3, 4, 45)
    bar = bolt_circle(bar, 10, 5, BOLT_R, 5.5, 4, 45)
    for sign in (-1, 1):
        for r in RADII:
            x = sign * r
            bar = bar.cut(disc(7.0, 10.5, 4.5, (x, 0)))
            for y in (-23, 23):
                bar = bar.cut(disc(2.5, -1, 16, (x, y)))
    block = disc(40, 0, 48).fuse(disc(6.99, -3, 3))
    for y in (-23, 23):
        block = block.cut(disc(3.3, -1, 50, (0, y)), disc(5.5, 41, 8, (0, y)))

    def screw(grip, engagement):
        # Threaded regions show root diameter for interference checks.
        return (
            disc(5, grip, 6)
            .fuse(disc(2.95, 0, grip), disc(2.45, -engagement, engagement))
            .clean()
        )

    return dict(
        bar=(bar.clean(), AL),
        block=(block.clean(), STEEL),
        block_screw=(screw(41, 9), STEEL),
        face_screw=(screw(10, 8), STEEL),
    )


def polar(shape, density):
    x, y, _ = shape.Center().toTuple()
    m = shape.Volume() * density * 1e-9
    return m, cq.Shape.matrixOfInertia(shape)[2][2] * density * 1e-15 + m * (
        x * x + y * y
    ) * 1e-6


def assembly(parts, r):
    shapes = {"rotor-bar": parts["bar"], "output-key": (clock_pin(), STEEL)}
    shapes.update(
        {
            f"joint-{n}": (s.translate((0, 0, -JOINT_MM)), rho)
            for n, (s, rho) in joint().items()
        }
    )
    for i in range(4):
        angle = math.radians(45 + 90 * i)
        shapes[f"face-screw-{i}"] = (
            parts["face_screw"][0].translate(
                (BOLT_R * math.cos(angle), BOLT_R * math.sin(angle), 0)
            ),
            STEEL,
        )
    for side in (-1, 1):
        shapes[f"block-{side}"] = (
            parts["block"][0].translate((r * side, 0, 14)),
            STEEL,
        )
        for y in (-23, 23):
            shapes[f"block-screw-{side}-{y}"] = (
                parts["block_screw"][0].translate((r * side, y, 14)),
                STEEL,
            )
    return shapes


def main(mesh=None):
    OUT.mkdir(parents=True, exist_ok=True)
    pieces = parts()
    for name in ("bar", "block"):
        cq.exporters.export(pieces[name][0], str(OUT / (name + ".step")))
    stations = {}
    for r in RADII:
        solids = assembly(pieces, r)
        assert all(s.isValid() and len(s.Solids()) == 1 for s, _ in solids.values())
        # Check the new fixture against itself and the purchased actuator envelope.
        # Internal contacts among the existing joint solids are covered by its own fit report.
        bare = {
            n: s
            for n, (s, _) in solids.items()
            if not n.startswith("joint-") or n == "joint-output-adapter"
        }
        assert not intersections(bare)
        for n, (s, _) in solids.items():
            if n.startswith("joint-") and n != "joint-output-adapter":
                assert all(
                    s.intersect(other).Volume() < 1e-5
                    for key, other in bare.items()
                    if key != "joint-output-adapter"
                )
        rotating = {k: polar(s, rho) for k, (s, rho) in solids.items() if k in bare}
        m = sum(v[0] for v in rotating.values())
        inertia = sum(v[1] for v in rotating.values())
        stations[r] = dict(
            weighed_pair_kg=sum(
                v[0] for k, v in rotating.items() if k.startswith("block")
            ),
            rotating_tare_kg=m,
            added_inertia_kgm2=inertia,
        )
        if r != RADII[0]:
            near = stations[RADII[0]]
            expected = near["weighed_pair_kg"] * (r * r - RADII[0] ** 2) * 1e-6
            assert abs(inertia - near["added_inertia_kgm2"] - expected) < 1e-8
        if r == RADII[-1]:
            installed = cq.Assembly(name="TA90-inertia-bench")
            if mesh:
                mesh.mkdir(parents=True, exist_ok=True)
            for name, (solid, _) in solids.items():
                installed.add(
                    solid,
                    name=name,
                    color=cq.Color(
                        "orange" if name.startswith("block-") else "lightgray"
                    ),
                )
                if mesh:
                    cq.exporters.export(
                        solid,
                        str(mesh / (name + ".stl")),
                        tolerance=0.06,
                        angularTolerance=0.12,
                    )
            path = OUT / "installed.step"
            installed.export(str(path))
            loaded = cq.importers.importStep(str(path)).solids().vals()
            assert len(loaded) == len(solids)
            assert (
                abs(
                    sum(o.Volume() for o in loaded)
                    - sum(o.Volume() for o, _ in solids.values())
                )
                < 0.01
            )
    report = dict(
        assembly="TA90-A-inertia-fixture-1",
        stations=stations,
        station_radius_mm=list(RADII),
        step_solids=len(loaded),
        rotation_axis="world +Z through TA90 pilot",
        stationary_joint_excluded=True,
        nominal_tare_includes=[
            "output-adapter",
            "output-key",
            "rotor-bar",
            "four face screws",
            "two registered blocks",
            "four block screws",
        ],
    )
    (OUT / "geometry.json").write_text(json.dumps(report, indent=2) + "\n")
    print(stations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meshes", type=Path)
    main(parser.parse_args().meshes)
