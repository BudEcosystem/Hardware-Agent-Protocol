"""A 1:1, true-coordinate template of the original motor deck finish operations."""

from pathlib import Path
import ezdxf
from parts import POSTS


def build():
    doc = ezdxf.new("R2010")
    doc.units = 4
    ms = doc.modelspace()
    for name, color in [("BORE", 7), ("UNDERSIDE_CSINK", 3), ("REFERENCE", 4)]:
        doc.layers.new(name, dxfattribs={"color": color})

    def circle(x, y, r, layer):
        ms.add_circle((x, y), r, dxfattribs={"layer": layer})

    def line(a, b):
        ms.add_line(a, b, dxfattribs={"layer": "REFERENCE"})

    def note(t, x, y):
        ms.add_text(t, dxfattribs={"layer": "REFERENCE", "height": 1.0}).set_placement(
            (x, y)
        )

    circle(0, 0, 9, "BORE")
    for i, (x, y) in enumerate(POSTS, 1):
        circle(x, y, 1.09, "BORE")
        circle(x, y, 1.98, "UNDERSIDE_CSINK")
        note("P" + str(i), x + 2.4, y + 0.5)
    for x, y in [(0, 0), (-15.5, 0), *POSTS]:
        line((x - 1, y), (x + 1, y))
        line((x, y - 1), (x, y + 1))
    note("Motor axis", -24, 1.8)
    line((-10, -21), (10, -21))
    line((-10, -22), (-10, -20))
    line((10, -22), (10, -20))
    note("20 mm check", -4, -20.5)
    note(
        "TOP VIEW: +Z toward observer. UNDERSIDE_CSINK indicates 90 degree countersinks FROM BELOW.",
        -24,
        -26,
    )
    note(
        "Ream center diameter 18.000-18.012. Drill 3x diameter 2.18. Countersink diameter 3.96.",
        -24,
        -28,
    )
    note(
        "Face all existing molded PCB posts to Z21.35, including P3 if using the PCB-ready deck.",
        -24,
        -30,
    )
    dest = Path(__file__).resolve().parent / "review" / "Motor-deck-machining.dxf"
    doc.saveas(dest)
    check = ezdxf.readfile(dest)
    assert (
        check.units == 4 and len(check.modelspace().query('CIRCLE[layer=="BORE"]')) == 4
    )


if __name__ == "__main__":
    build()
