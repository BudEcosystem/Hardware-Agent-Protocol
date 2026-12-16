"""Build the stationary indexing bench and check the complete angular sweep in CAD."""

import argparse
import json
import math
from pathlib import Path

import cadquery as cq
from cad import bolt_circle, clock_pin, disc, ring
from index_gauge.design import CAD, HERE
from kit import ROOT
from index_gauge.beam_station import STATIONS, RADIUS


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, cq.Vector(x, y, z))


def turn(shape, deg):
    return shape.rotate((0, 0, 0), (0, 0, 1), deg)


def build(meshes):
    # The origin is the underside of the joint. Plate top is z=0 mm.
    base = (
        box(-85, -85, -12, 295, 215, 12).fuse(ring(24, 9, 0, 2)).cut(disc(9, -13, 16))
    )
    base = (
        bolt_circle(base, -13, 14, 40, 2.5, 4, 45).cut(disc(2, -7, 8, (34, 0))).clean()
    )
    for x in (-73, 198):
        for y in (-73, 118):
            base = base.cut(disc(3.3, -13, 15, (x, y)))
    # Each one-piece yoke has a 19 mm free gap; its threaded sensor heads end flush with the arms.
    yoke = (
        box(173, -18, 0, 30, 36, 8)
        .fuse(
            box(181, -8, 8, 12, 16, 181),
            box(136, -8, 160, 47, 16, 5),
            box(136, -8, 184, 47, 16, 5),
        )
        .clean()
    )
    for x in RADIUS.values():
        yoke = yoke.cut(disc(1.65, 159, 32, (x, 0)))
    for y in (-12.0, 12.0):
        yoke = yoke.cut(disc(3.3, -1, 10, (188, y)))
        for deg in STATIONS.values():
            base = base.cut(turn(disc(2.5, -13, 14, (188, y)), deg))
    assert yoke.isValid() and len(yoke.Solids()) == 1
    base = base.clean()
    tool = (
        cq.importers.importStep(str(CAD / "installed-flag.step"))
        .val()
        .translate((0, 0, 160))
    )
    flange = (
        cq.importers.importStep(str(CAD / "flag.step")).val().translate((0, 0, 160))
    )
    spindle = cq.importers.importStep(str(ROOT / "generated/joint.step")).val()
    fixed = {f"Yoke-{k}": turn(yoke, v) for k, v in STATIONS.items()}
    # Reserved volumes outside the tapped arms for locknuts and straight fiber exits.
    # Only the flush emitting faces bound the moving gap.
    heads = {}
    for station, deg in STATIONS.items():
        for channel, r in RADIUS.items():
            for side, z in (("lower", 143), ("upper", 189)):
                body = disc(4.5, z, 17, (r, 0))
                heads[f"Fiber-{station}-{channel}-{side}"] = turn(body, deg)
    assembly = cq.Assembly(name="Rotary-index-bench")
    for name, s in {"Base": base, "Base-key": clock_pin(), **fixed, **heads}.items():
        assembly.add(s, name=name)
        cq.exporters.export(s, str(meshes / (name + ".stl")), tolerance=0.03)
    # Preserve the nine tool components for hardware exchange.
    assembly.add(cq.Assembly.load(str(CAD / "spindle.step")), name="Installed-spindle")
    assert base.intersect(spindle).Volume() < 1e-5
    assert fixed["Yoke-A"].distance(fixed["Yoke-B"]) > 25
    cq.exporters.export(yoke, str(CAD / "yoke.step"))
    cq.exporters.export(base, str(CAD / "base.step"))
    assembly.export(str(CAD / "station.step"))
    for name, s in fixed.items():
        assert spindle.distance(s) > 50 and base.intersect(s).Volume() < 1e-6
    # Continuous conservative swept volumes. Hardware near the hub is inside R50;
    # the gauge blade reaches sqrt(169²+3²), and only occupies z=170..178.
    hub = disc(50, 151.6, 26)
    blade = disc(math.hypot(169, 3), 170, 8)
    sweep = hub.fuse(blade).clean()
    assert tool.cut(sweep).Volume() < 1e-4
    gaps = {k: sweep.distance(s) for k, s in fixed.items()}
    for d in gaps.values():
        assert abs(d - 5) < 1e-5
    head_gap = min(sweep.distance(h) for h in heads.values())
    assert head_gap > 5
    for station in STATIONS:
        for side in ("lower", "upper"):
            gap = heads[f"Fiber-{station}-web-{side}"].distance(
                heads[f"Fiber-{station}-hole-{side}"]
            )
            assert abs(gap - 5) < 1e-5
    # Verify both beam centers and the actual flag bore with independent OCCT intersections.
    beams = {}
    for target, deg in STATIONS.items():
        flag = turn(flange, deg)
        beams[target] = {}
        for label, r in RADIUS.items():
            ray = turn(disc(0.4, 165, 19, (r, 0)), deg)
            volume = flag.intersect(ray).Volume()
            assert (volume > 3.9) if label == "web" else (volume < 1e-7)
            assert fixed[f"Yoke-{target}"].intersect(ray).Volume() < 1e-7
            beams[target][label] = volume
    result = dict(
        continuous_sweep_gap_mm=gaps,
        sweep_to_head_keepout_mm=head_gap,
        blade_radius_mm=math.hypot(169, 3),
        beam_gap_mm=19,
        beam_occluded_mm3=beams,
        station_angles_deg=STATIONS,
        base_size_mm=[295, 215, 12],
        spindle_to_yokes_mm={k: spindle.distance(s) for k, s in fixed.items()},
    )
    (CAD / "station-fit.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("meshes", type=Path)
    build(cli.parse_args().meshes)
