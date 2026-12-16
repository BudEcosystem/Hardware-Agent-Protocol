"""Two inspection plug blanks. Final dimensions and calibration govern their use."""

from pathlib import Path
import math
import cadquery as cq
from solids import hexwire
from parts import cyl, hexagon

P = Path(__file__).resolve().parent
out = P / "tooling"
out.mkdir(exist_ok=True)
for label, af in [("GO", 15.491), ("NO-GO", 15.521)]:
    # The lower pilot and rounded-off corners also clear the receiver's internal corners.
    lead = cq.Solid.makeLoft([hexwire(af - 0.25, 0), hexwire(af, 0.12)], ruled=True)
    blade = (
        hexagon(af / math.sqrt(3), 0.12, 1.95)
        .fuse(lead)
        .intersect(cyl(8.89, -0.01, 1.96))
    )
    tool = blade.fuse(cyl(10.10, 1.95, 3.95), cyl(5.5, 3.95, 18.0)).clean()
    path = out / (label + " receiver plug.step")
    cq.exporters.export(tool, str(path))
    s = cq.importers.importStep(str(path)).val()
    assert len(s.Solids()) == 1 and s.isValid()
