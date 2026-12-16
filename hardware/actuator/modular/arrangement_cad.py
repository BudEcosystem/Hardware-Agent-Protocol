"""Recover the terminal mating face and key from exported STEP solids after commissioning."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from cad import AL, STEEL, clock_pin, elbow, export_layout, joint, link, location
from kit import EXITS, Layout


def cylinders(shape, radius, height):
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue
        cyl = BRepAdaptor_Surface(face.wrapped).Cylinder()
        if (
            abs(cyl.Radius() - radius) < 1e-7
            and abs(face.Area() - 2 * math.pi * radius * height) < 1e-5
        ):
            yield (
                np.array(face.Center().toTuple()),
                np.array(cyl.Axis().Direction().Coord()),
            )


def read_flange(step):
    shape = cq.importers.importStep(str(step)).val()
    solids = shape.Solids()
    assert shape.isValid() and len(solids) == 13
    pilots = list(cylinders(shape, 24, 2))
    assert len(pilots) == 3
    mid, axis = max(pilots, key=lambda row: np.linalg.norm(row[0][:2]))
    if mid[:2] @ axis[:2] < 0:
        axis = -axis
    flange = mid - axis  # midpoint of the 2 mm projecting pilot
    stems = []
    for solid in solids:
        if 120 < solid.Volume() < 140:
            stems.extend(cylinders(solid, 2, 7))
    assert len(stems) == 3
    center, _ = min(stems, key=lambda row: np.linalg.norm(row[0] - flange))
    radial = center - flange
    recess = radial @ axis
    radial -= recess * axis
    assert abs(recess + 3.5) < 1e-5 and abs(np.linalg.norm(radial) - 34) < 1e-5
    key = radial / np.linalg.norm(radial)
    rotation = np.column_stack((key, np.cross(axis, key), axis))
    return flange, rotation, len(solids)


def build(out):
    parts = {
        "joint": joint(),
        "link": {"link": (link(), AL)},
        "elbow": {"elbow": (elbow(), AL)},
    }
    for name, pieces in parts.items():
        pieces[name + "-key"] = clock_pin().moved(location(EXITS[name])), STEEL
    for name in ("original", "reclocked"):
        root = out / name
        evidence = json.loads((root / "receipt.json").read_text())
        layout = Layout.read(root / "layout.json")
        assert (
            layout.identity == evidence["assembly"]
            and evidence["operation"]["state"] == "completed"
        )
        step = root / "settled.step"
        export_layout(layout, parts, [evidence["settled_deg"]], step)
        origin, rotation, n = read_flange(step)
        np.testing.assert_allclose(origin, evidence["final_mm"], atol=1e-6, rtol=0)
        angle = np.radians(evidence["settled_deg"] + 90 * evidence["clock"])
        expected = np.array(
            [
                [0, -np.sin(angle), np.cos(angle)],
                [0, np.cos(angle), np.sin(angle)],
                [-1, 0, 0],
            ]
        )
        np.testing.assert_allclose(rotation, expected, atol=1e-7, rtol=0)
        row = dict(
            assembly=layout.identity,
            operation_id=evidence["operation"]["operationId"],
            solids=n,
            terminal_face_mm=origin.tolist(),
            rotation=rotation.tolist(),
            hms_position_difference_mm=float(
                np.linalg.norm(origin - evidence["final_mm"])
            ),
            step_sha256=hashlib.sha256(step.read_bytes()).hexdigest(),
        )
        (root / "step-readback.json").write_text(json.dumps(row, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    build(p.parse_args().out)
