"""Recover the service fasteners from the planar STEP and export the two editable clearance meshes."""

import argparse
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np

from kit import Layout, ROOT
from seam_service_cad import seated


def generate(out):
    layout = Layout.read(ROOT / "layouts/planar.json")
    frames, _ = layout.frames([0] * layout.axes)
    hardware = sorted(seated().Solids(), key=lambda s: s.Volume(), reverse=True)
    meshes = {}
    for label, shape in zip(("screw", "washer"), hardware, strict=True):
        pts, faces = shape.tessellate(0.05, 0.12)
        meshes[label] = dict(points=[p.toTuple() for p in pts], faces=faces)
    (out / "fastener-meshes.json").write_text(
        json.dumps(meshes, separators=(",", ":")) + "\n"
    )
    nominal_washer = math.pi * (6**2 - 3.2**2) * 1.6
    step = cq.importers.importStep(str(out / "planar.step")).val()
    washers = [s for s in step.Solids() if abs(s.Volume() - nominal_washer) < 1e-5]
    screws = [s for s in step.Solids() if abs(s.Volume() - hardware[0].Volume()) < 1e-5]
    report = json.loads((out / "planar.json").read_bytes())
    expected = len(report["stations"])
    assert len(washers) == len(screws) == expected
    errors = []
    for row in report["stations"]:
        frame = frames[row["receiver"] - 1]
        p = np.array(row["axis_origin_mm"])
        for parts, local_z in ((washers, 10.8), (screws, hardware[0].Center().z)):
            target = p + frame[:3, 2] * local_z
            distances = [np.linalg.norm(s.Center().toTuple() - target) for s in parts]
            index = int(np.argmin(distances))
            errors.append(float(distances[index]))
            parts.pop(index)
    assert max(errors) < 2e-5
    measured = dict(
        washers=expected,
        screws=expected,
        solids=len(step.Solids()),
        maximum_center_error_mm=max(errors),
        nominal_washer_volume_mm3=nominal_washer,
    )
    (out / "planar-readback.json").write_text(json.dumps(measured, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    generate(p.parse_args().out)
