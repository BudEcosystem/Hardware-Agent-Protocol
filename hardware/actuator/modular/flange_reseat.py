"""Export TA90-A first-article coupons and test in-plane reseating in their STEP solids."""

import argparse
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import clock_pin, disc, input_face, output_face
from check_fit import overlap
from kit import BOLT_R, KEY_R, LINK_MM

OUT = Path(__file__).resolve().parent / "generated/flange-coupons"


def reload_part(name, shape):
    path = OUT / f"{name}.step"
    cq.exporters.export(shape, str(path))
    loaded = cq.importers.importStep(str(path)).val()
    assert loaded.isValid() and len(loaded.Solids()) == 1
    assert abs(loaded.Volume() - shape.Volume()) < 1e-4
    return loaded


def pose(clock, degrees, pilot_gap):
    angle = math.radians(degrees)
    chord = np.array([math.cos(angle) - 1, math.sin(angle)])
    # Translate the receiver axis towards the fixed output pin until its pilot touches.
    shift = -chord / np.linalg.norm(chord) * pilot_gap
    loc = cq.Location(cq.Vector(*shift, 0), cq.Vector(0, 0, 1), clock * 90 + degrees)
    return loc, LINK_MM * chord + shift


def main(mesh_folder=None):
    OUT.mkdir(exist_ok=True)
    receiver = reload_part("input-face", input_face())
    output = reload_part("output-face", output_face(0))
    pin = reload_part("diamond-pin", clock_pin())
    if mesh_folder:
        mesh_folder.mkdir(parents=True, exist_ok=True)
        for name, part in (
            ("receiver", receiver),
            ("output", output),
            ("locator", pin),
        ):
            cq.exporters.export(
                part,
                str(mesh_folder / (name + ".stl")),
                tolerance=0.01,
                angularTolerance=0.08,
            )
    pilot_gap = (48.08 - 48.00) / 2
    pin_gap = (4.02 - 3.98) / 2
    limit = math.degrees(2 * math.asin((pilot_gap + pin_gap) / (2 * KEY_R)))
    bolts = cq.Compound.makeCompound(
        [
            disc(3.0, 0.001, 9.998, (BOLT_R * math.cos(a), BOLT_R * math.sin(a)))
            for a in map(math.radians, range(45, 360, 90))
        ]
    )
    profiles = []
    for clock in range(4):
        rows = []
        at_limit = []
        for sign in (-1, 1):
            for offset in (-0.01, 0.01):
                angle = sign * (limit + offset)
                loc, _ = pose(clock, angle, pilot_gap)
                moved = receiver.moved(loc)
                pin_overlap = overlap(pin, moved)
                assert (pin_overlap > 1e-5) if offset > 0 else (pin_overlap < 1e-7)
                face_overlap = overlap(output, moved)
                bolt_overlap = overlap(bolts, moved)
                assert max(face_overlap, bolt_overlap) < 1e-7
                rows.append(
                    dict(
                        angle_deg=angle,
                        pin_interference_mm3=pin_overlap,
                        face_interference_mm3=face_overlap,
                        bolt_interference_mm3=bolt_overlap,
                    )
                )
            at_limit.append(pose(clock, sign * limit, pilot_gap)[1])
        profiles.append(
            dict(
                index=clock,
                poses=rows,
                opposed_point_separation_mm=float(
                    np.linalg.norm(at_limit[1] - at_limit[0])
                ),
            )
        )
    result = dict(
        revision="TA90-A",
        pilot_radial_gap_mm=pilot_gap,
        pin_tangential_gap_mm=pin_gap,
        one_sided_free_clock_deg=limit,
        relative_clock_sweep_deg=2 * limit,
        transverse_inspection_radius_mm=LINK_MM,
        clock_positions=profiles,
        assumptions="Nominal concentric geometry, rigid, coplanar, unclamped, no friction. Opposed point is at world +X for each indexing.",
    )
    (OUT / "reseating.json").write_text(json.dumps(result, indent=2) + "\n")
    print(limit, profiles[0]["opposed_point_separation_mm"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh-folder", type=Path)
    main(parser.parse_args().mesh_folder)
