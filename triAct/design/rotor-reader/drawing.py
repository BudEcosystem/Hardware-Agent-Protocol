"""Generate the metric first-article interface and inspection sketch."""

from pathlib import Path
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor

P = Path(__file__).resolve().parent
c = Canvas(str(P / "cad/Rotor-reader-interface.pdf"), pagesize=(842, 595))
c.setTitle("RR | Motor shaft, four-pole-piece carrier and reader cassette")


def title(main, sub):
    c.setFillColor(HexColor("#152f30"))
    c.rect(0, 539, 842, 56, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(30, 566, main)
    c.setFont("Helvetica", 10)
    c.drawString(30, 548, sub)


def txt(x, y, s, sz=10):
    c.setFillColor(HexColor("#263638"))
    c.setFont("Helvetica", sz)
    c.drawString(x, y, s)


def leader(x, y, ex, ey, s):
    c.setStrokeColor(HexColor("#55746b"))
    c.line(x, y, ex, ey)
    txt(ex + 3, ey + 2, s, 9)


def outline(x, y, w, h, color):
    c.setFillColor(HexColor(color))
    c.setStrokeColor(HexColor("#354b4a"))
    c.rect(x, y, w, h, fill=1)


def note(y, s):
    txt(32, y, s, 10)


title(
    "Motor-side rotor witness | first article",
    "RR01 to RR06 | mm | nominal installed cartridge coordinates | inspection sketch; STEP files define the machined forms",
)
bx, by, sc = 240, 88, 39


def z(d):
    return by + (d - 18.0) * sc


def x(d):
    return bx + d * sc


outline(x(-2.5), z(19.3), 5 * sc, 1 * sc, "#547269")
outline(x(-3.78), z(20.645), 7.56 * sc, 2.13 * sc, "#bd985d")
outline(x(-0.75), z(20.99), 1.5 * sc, 8.36 * sc, "#a0afb2")
outline(x(-3.42), z(20.70), 6.84 * sc, 0.15 * sc, "#d5ba84")
for a in [-1.93, 1.93]:
    outline(
        x(a - 0.79),
        z(20.91),
        1.5875 * sc,
        1.5875 * sc,
        "#697a84" if a < 0 else "#a75b4b",
    )
c.setStrokeColor(HexColor("#324c51"))
c.line(x(-4), z(29.35), x(4), z(29.35))
c.line(x(-3.6), z(21.735), x(3.23), z(21.735))
leader(x(0.75), z(28), x(2.6), z(28.2), "RR01 integral motor shaft, nominal D1.50")
leader(x(-2.8), z(29.35), 38, 522, "Motor locating face Z29.350")
leader(x(3.65), z(21.735), 445, 275, "Transverse pin center Z21.735")
leader(x(3.78), z(22.775), 442, 314, "Rotor top Z22.775 | lower pinion screw Z23.080")
leader(x(3.53), z(20.70), 450, 149, "Swaged nonmagnetic keeper 0.150 thick")
leader(x(-2.5), z(20.3), 32, 130, "AS5200L max body Z20.300")
leader(x(0), z(19.3), 400, 92, "Sensor board top Z19.300")
txt(485, 490, "Nominal shaft-to-gear machining", 15)
for yy, s in enumerate(
    [
        "Motor shaft projection 8.360 +/-0.040 from face.",
        "Retain original pinion nose seating and clamp length.",
        "Ground shaft D1.490 to 1.500; D-flat offset +0.575.",
        "Finish D below Z22.960; leave pinion seat round.",
        "Match pin to reamed shaft with 0.001-0.003 interference.",
        "Prototype carrier passage diameter 0.458 to 0.464.",
        "Stake near pin end; inspect both retaining shoulders.",
        "Turn assembled target TIR <=0.040 for first article.",
        "Grade all four cubes individually for field and polarity.",
    ]
):
    txt(485, 468 - 18 * yy, s)
note(
    47,
    "No physical sample is qualified. Inspect rotor end float, runout and molded Hall height. Use a traceable motor-angle reference under winding current and load.",
)
note(
    29,
    "CAD section is schematic. Source retains an unchanged motor barrel and original gear centers. Vendor approval for the special factory shaft is required.",
)
c.showPage()
title(
    "Reader registration | cartridge-local plan",
    "Viewed toward the board from the magnet side (+Z) | schematic magnification | true KiCad footprint is the electrical authority",
)
x0, y0, fac = 290, 285, 24


def px(xx):
    return x0 + (xx + 15.5) * fac


def py(yy):
    return y0 + yy * fac


outline(px(-19.7), py(-7.48), 7.7 * fac, 12.48 * fac, "#789b8b")
outline(px(-18), py(0.17 - 2.5), 5 * fac, 5 * fac, "#51615f")
outline(px(-17.1), py(-7.3), 3.2 * fac, 3.2 * fac, "#687477")
for X, Y, R in [
    (-15.5, 0, 3.78),
    (-15.5, 0, 1),
    (-21.04, -5.27, 0.7),
    (-12.6, -9.03, 0.7),
]:
    c.setStrokeColor(HexColor("#8c4836"))
    c.circle(px(X), py(Y), fac * R)
for i in range(6):
    c.setFillColor(HexColor("#cf9e63"))
    c.circle(px(-18.25 + i * 1.1), py(4.25), 0.40 * fac, stroke=1, fill=1)
for k, s in enumerate(
    [
        "Board 7.70 x 12.48 x 0.60, bare underside.",
        "Board opposing limits X -19.70 / -12.00, Y -7.48 / +5.00.",
        "Top solder land plane Z19.300; head outline fixed by KiCad.",
        "Hall ring R1; mean surface Z19.533 / 19.881.",
        "AS5200L nominal center (-15.50,+0.17), Hall (-15.50,0).",
        "Four magnets 1.5875 square, each R2.30; angular offset 33 deg.",
        "M1.4 attachment centers (-21.04,-5.27), (-12.60,-9.03).",
        "2 x M1.4 x 3 DIN 963 under cassette; 2 x DIN 934 nuts.",
        "Bore D4.48 radial at local Z28.00 for flexible RR06 gland.",
        "Field cable D3.00 max, 15.00 mm minimum static radius.",
        "All six J1 pads form a straight 1.10 mm pitch row (Y4.25).",
        "Measure actual field interference, dark current and AS5200L diagnostics.",
    ]
):
    txt(443, 480 - 25 * k, s)
note(
    50,
    "M1.4 thread bodies use nominal envelopes. Obtain real screws, board, wires, motor, and sample the cover/deck for a gauged assembly before batch duplication.",
)
note(
    30,
    "Dimensioned installation study. Build from the native and STEP in the same release. Machining stock, magnet selection and electrical first articles require RFQs.",
)
c.save()
