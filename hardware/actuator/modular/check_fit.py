"""Inspect exported module STEP solids at their mating planes with OpenCASCADE."""

import json
import math

import cadquery as cq
import numpy as np

from cad import OUT, disc, location
from kit import BOLT_R, EXITS, transform


def overlap(a, b):
    common = a.intersect(b)
    return sum(s.Volume() for s in common.Solids())


def main():
    inputs, outputs = {}, {}
    # Clip down to the full material thickness on each side of the mating plane.
    window = cq.Solid.makeBox(180, 180, 24, cq.Vector(-90, -90, -11))
    for kind, end in EXITS.items():
        shape = cq.importers.importStep(str(OUT / f"{kind}.step")).val()
        inputs[kind] = shape.intersect(window)
        outputs[kind] = shape.moved(location(np.linalg.inv(end))).intersect(window)
    tests = []
    for kind, solid in inputs.items():
        for quadrant in range(4):
            a = math.radians(45 + 90 * quadrant)
            xy = (BOLT_R * math.cos(a), BOLT_R * math.sin(a))
            # Probe the full receiving flange with the shank and a cap-head access envelope at the rear.
            assert overlap(solid, disc(3.15, 0, 10, xy)) < 1e-4, (kind, "M6 clearance")
            assert overlap(solid, disc(5.25, 10.001, 2.9, xy)) < 1e-4, (kind, "head access")
            assert overlap(outputs[kind], disc(2.45, -8, 8, xy)) < 1e-4, (kind, "M6 tap drill")
    for parent, output in outputs.items():
        for child, inlet in inputs.items():
            for clock in range(4):
                contact = overlap(output, inlet.moved(location(transform(roll_z=90 * clock))))
                assert contact < 1e-4, (parent, child, clock, contact)
                tests.append(contact)
    # Negative control: a displaced pilot must foul the receiving land.
    shifted = overlap(outputs["joint"], inputs["link"].translate((1, 0, 0)))
    misclock = overlap(outputs["joint"], inputs["link"].moved(location(transform(roll_z=45))))
    assert shifted > 1 and misclock > 1
    report = {
        "kernel": "OpenCASCADE via CadQuery",
        "step_mates": len(tests),
        "largest_interference_mm3": max(tests),
        "one_mm_offset_interference_mm3": shifted,
        "wrong_45_deg_interference_mm3": misclock,
        "bolt_paths_per_module": 4,
        "scope": "Nominal solids and fastener access at the mating faces.",
    }
    (OUT / "fit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    main()
