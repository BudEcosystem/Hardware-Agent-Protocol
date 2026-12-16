"""Bench setup and machining sheets for the wrist proof lever."""

from pathlib import Path
import json
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from reportlab.lib.colors import HexColor
from PIL import Image

F = (
    Path(__file__).resolve().parent
    / "generated/post-mount/dynamic-loads/power/brake-faults/coupon/wrist-proof"
)
props = json.loads((F / "properties.json").read_text())
c = canvas.Canvas(str(F / "proof-fixture.pdf"), pagesize=(840, 600))
ink = HexColor("#17383e")
gray = HexColor("#4d666c")


def hdr(s, title):
    c.setFillColor(gray)
    c.setFont("Helvetica", 10)
    c.drawString(38, 565, "BUD   /   TRIACT      |      RESTRAINED WRIST PROOF")
    c.drawRightString(803, 565, s)
    c.setFillColor(ink)
    c.setFont("Helvetica-Bold", 25)
    c.drawString(38, 523, title)


def line(x, y, txt):
    c.setFillColor(ink)
    c.setFont("Helvetica", 11)
    c.drawString(x, y, txt)


hdr("1 / 2", "Reversible 0.294 N m wrist load")
im = Image.open(F / "wrist-proof.png").convert("RGBA")
im = im.crop(im.getchannel("A").getbbox())
c.drawImage(
    ImageReader(im),
    28,
    75,
    width=430,
    height=410,
    anchor="c",
    preserveAspectRatio=True,
    mask="auto",
)
x = 473
for i, txt in enumerate(
    [
        "Hold the joint axis horizontal and the lever level.",
        "The stock 130 mm link separates the clamp and lever.",
        "Install one complete mass stack at the +100 mm end.",
        "Repeat with that same stack at the opposite end.",
        "Remove the stack for the zero-load control.",
        "",
        f'Modeled stack mass: {1000*props["mass_stack_kg"]:.2f} g, including screws.',
        "Use measured mass, horizontal radius and local gravity",
        "to calculate the reference torque at each lever angle.",
        "Record unloaded tare first and recheck it after reversal.",
        "",
        "Record input torque, clamp reaction and output angle",
        "from independent calibrated channels. The virtual trial",
        "samples at 1 ms and checks release on a 4 ms edge.",
        "Measure actual sensor phase, delay and uncertainty.",
        "",
        "The screw-adjusted coupon is a static test article.",
        "The dynamic replay assumes automatic clamp closure.",
    ]
):
    line(x, 475 - 20 * i, txt)
line(
    38,
    35,
    "All lengths in mm. CAD includes the joint, both seams, link, lever, slug and fasteners. A restrained stand and measuring instruments are required.",
)
c.showPage()
hdr("2 / 2", "Lever and captive mass")
cx, cy, k = 289, 332, 1.73
c.setStrokeColor(ink)
c.setLineWidth(1.5)
# Draw the union outline of the round flange and tangent-width arms in plan.
from math import sqrt, asin, degrees

half = 12 * k
radius = 48 * k
at = sqrt(radius**2 - half**2)
angle = degrees(asin(half / radius))
c.arc(cx - radius, cy - radius, cx + radius, cy + radius, angle, 180 - 2 * angle)
c.arc(cx - radius, cy - radius, cx + radius, cy + radius, 180 + angle, 180 - 2 * angle)
for sign in (-1, 1):
    xx = cx + sign * 100 * k
    for yy in (cy + half, cy - half):
        c.line(cx + sign * at, yy, xx, yy)
    c.arc(xx - half, cy - half, xx + half, cy + half, 90 if sign == -1 else 270, 180)
    for y in (-5.5, 5.5):
        c.circle(xx, cy + y * k, 1.65 * k)
for r in (9, 24.04):
    c.circle(cx, cy, r * k)
from math import sin, cos, radians

for a in range(0, 360, 90):
    c.circle(cx + 34 * k * cos(radians(a)), cy + 34 * k * sin(radians(a)), 2.01 * k)
    c.circle(
        cx + 40 * k * cos(radians(a + 45)), cy + 40 * k * sin(radians(a + 45)), 3.3 * k
    )
c.setDash(3, 3)
c.line(60, cy, 515, cy)
c.line(cx, cy - 103, cx, cy + 106)
c.setDash()
for sign in (-1, 1):
    xx = cx + sign * 100 * k
    c.line(xx, cy + half + 2, xx, 450)
    a, b = sorted((xx, cx))
    c.line(a, 439, b, 439)
    for endpoint in (a, b):
        c.line(endpoint - 3, 436, endpoint + 3, 442)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString((xx + cx) / 2, 445, "100.00")
line(38, 193, "Lever A  |  6061-T6 plate, 10 thick. Both ends R12, arm width 24.")
line(
    38,
    173,
    "Four M4 x 0.7 through taps, two per end, spaced 11.00 symmetrically about the centerline.",
)
line(
    38,
    153,
    "Center face follows TA90 input. Interface bore, counterbore, clock pockets and mounting holes are defined in STEP.",
)
line(
    38,
    118,
    "Slug B  |  Steel cylinder, diameter 42, length 27.43. Two diameter 4.5 holes through, spaced 11.00 symmetrically.",
)
line(
    38,
    98,
    "Fasten with two M4 x 35 socket head screws. Nominal penetration 7.57. Check grip and bottom clearance on the finished parts.",
)
line(
    38,
    64,
    "Inspection: measure the mass of the complete stack, the effective radius at both signs, the shaft angle and unloaded imbalance.",
)
line(
    38,
    44,
    "Check screw retention, actual seating, concentricity and the measured reaction before using the fixture as a calibration reference.",
)
sx, sy = 677, 347
c.circle(sx, sy, 50)
for y in (-5.5, 5.5):
    c.circle(sx, sy + y * (50 / 21), 2.25 * (50 / 21))
c.setDash(3, 3)
c.line(sx - 63, sy, sx + 63, sy)
c.line(sx, sy - 65, sx, sy + 65)
c.setDash()
line(618, 264, "Slug B, front view")
c.showPage()
c.save()
