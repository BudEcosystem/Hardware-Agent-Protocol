"""Export the single-piece clip spindle and cam with exact circular arcs and flats."""

import json
from pathlib import Path

import cadquery as cq
import numpy as np

from cam_profile import CENTER, CLOSED_HEIGHT, OPEN, OPEN_HEIGHT, RADIUS, margins

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
OUT.mkdir(exist_ok=True)
# The upper D land is a gauge interface pending measurement of the installed drive.
cam = (
    cq.Workplane("XY")
    .workplane(offset=-1.7)
    .center(*CENTER)
    .circle(RADIUS)
    .extrude(1.7)
)
for angle, height in ((0, CLOSED_HEIGHT), (OPEN, OPEN_HEIGHT)):
    waste = cq.Workplane("XY").box(22, 22, 12).translate((0, -11 - height, 0))
    cam = cam.cut(waste.rotate((0, 0, 0), (0, 0, 1), -angle))
journal = cq.Workplane("XY").circle(1.65).extrude(2.95)
key = cq.Workplane("XY").workplane(offset=2.95).circle(1.1).extrude(1.8)
key = key.cut(cq.Workplane("XY").box(4, 5, 5).translate((2.80, 0, 4)))
part = cam.union(journal).union(key).val()
assert part.isValid() and len(part.Solids()) == 1
cq.exporters.export(part, str(OUT / "SC1-cam-spindle.step"))
back = cq.importers.importStep(str(OUT / "SC1-cam-spindle.step")).val()
assert abs(part.Volume() - back.Volume()) < 1e-6 and back.isValid()
verts, faces = part.tessellate(0.006, 0.035)
np.savez_compressed(
    OUT / "cam-mesh.npz", vertices=[v.toTuple() for v in verts], faces=faces
)
info = margins()
info["solid_mm3"] = part.Volume()
info["solid_count"] = len(part.Solids())
info["interface"] = (
    "One machined cam, round journal Ø3.30 × 2.95 and gauge-only upper D land Ø2.20 × 1.80 mm with a 0.30 mm flat. Actual actuator socket and axial restraint require survey."
)
(OUT / "cam-profile.json").write_text(json.dumps(info, indent=2) + "\n")
print({k: v for k, v in info.items() if k != "cases"})
