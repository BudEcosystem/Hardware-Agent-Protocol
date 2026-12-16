"""Paired insulating socket spacers. Model units are millimetres."""

from pathlib import Path
import cadquery as cq

P = Path(__file__).resolve().parent
gap = 3.40
body = cq.Workplane("XY").box(2.6, 51.2, gap, centered=(True, True, False))
positions = [(0, 2.54 * (i - 9.5)) for i in range(20)]
part = body.faces(">Z").workplane().pushPoints(positions).cboreHole(1.35, 2.12, 0.65)
solid = part.val()
assert solid.isValid() and len(solid.Solids()) == 1
cq.exporters.export(solid, str(P / "review/socket-spacer.step"))
cq.exporters.export(
    solid, str(P / "review/socket-spacer.stl"), tolerance=0.01, angularTolerance=0.08
)
print(
    "Make two electrically insulating strips. Volume per strip", solid.Volume(), "mm3"
)
