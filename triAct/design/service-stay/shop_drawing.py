"""Produce dimensioned manufacturing sheets and reopen each neutral solid."""

from pathlib import Path
import json
import math
import hashlib
import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

HERE = Path(__file__).resolve().parent
REV = HERE / "review"
CAD = HERE / "cad"
names = ("S1-long-fork", "S2-keyed-nutplate", "T1-thumb-key")
shapes = {n: cq.importers.importStep(str(CAD / (n + ".step"))).val() for n in names}
report = {}
for n, s in shapes.items():
    assert len(s.Solids()) == 1 and s.isValid()
    b = s.BoundingBox()
    report[n] = dict(
        sha256=hashlib.sha256((CAD / (n + ".step")).read_bytes()).hexdigest(),
        solid_count=1,
        extents_mm=[round(i, 4) for i in (b.xlen, b.ylen, b.zlen)],
        volume_mm3=round(s.Volume(), 4),
    )
(REV / "step-check.json").write_text(json.dumps(report, indent=2) + "\n")
metal = "#1c3d46"
warm = "#aa6333"
blue = "#377586"
gray = "#53656a"


def page(no, title, sub):
    f = plt.figure(figsize=(11.69, 8.27))
    f.text(0.06, 0.92, title, fontsize=23, weight="bold", color=metal)
    f.text(0.06, 0.875, sub, fontsize=11, color=gray)
    f.text(
        0.06,
        0.035,
        "TRIACT   /   STATIONARY ROTARY JOINT     •     MILLIMETRES     •     DO NOT SCALE",
        fontsize=8.5,
        color=gray,
    )
    f.text(0.90, 0.035, f"{no} / 3", fontsize=9, color=gray)
    return f


def panel(f, rect, lim):
    a = f.add_axes(rect)
    a.set_aspect("equal")
    a.set_xlim(*lim[0])
    a.set_ylim(*lim[1])
    a.axis("off")
    return a


def sec(a, shape, plane, at, indices, color=metal):
    s = cq.Workplane(plane, origin=at).newObject([shape]).section().val()
    for e in s.Edges():
        pts, _ = e.sample(max(2, math.ceil(e.Length() / 0.12)))
        vs = [v.toTuple() for v in pts]
        a.plot(
            [v[indices[0]] for v in vs], [v[indices[1]] for v in vs], lw=1.05, c=color
        )


def dimension(a, p, q, label):
    a.annotate(
        "",
        xy=q,
        xytext=p,
        arrowprops=dict(arrowstyle="<->", color=gray, lw=0.8, shrinkA=0, shrinkB=0),
    )
    a.text(
        (p[0] + q[0]) / 2,
        (p[1] + q[1]) / 2,
        label,
        ha="center",
        va="center",
        fontsize=8.1,
        color=metal,
        rotation=90 if p[0] == q[0] else 0,
        bbox=dict(pad=0.4, fc="white", ec="none"),
    )


def note(f, x, y, heading, lines):
    f.text(x, y, heading, fontsize=12, color=metal, weight="bold")
    for i, line in enumerate(lines):
        f.text(x, y - 0.033 - 0.029 * i, line, fontsize=9.0, color=gray)


with PdfPages(REV / "Stay-joint-drawings.pdf") as pdf:
    f = page(
        1,
        "One-piece long reaction fork",
        "S1   |   6061-T6 / T651 stock. Spindle axis X0 Y0. Local +Z points toward the operator’s handwheel.",
    )
    a = panel(f, [0.055, 0.39, 0.42, 0.44], ((-57, -15), (-4, 32)))
    sec(a, shapes[names[0]], "YZ", (5.4, 0, 0), (1, 2))
    a.text(-55, 29, "SIDE SECTION   •   X +5.4", fontsize=9, color=gray)
    dimension(a, (-51.05, -1.8), (-46, -1.8), "5.05")
    dimension(a, (-31.4, 1), (-31.4, 6), "5.00")
    a.plot([-46, -46], [0.5, 9], ":", color=warm)
    a.text(-45.4, 7.5, "M4 axis", fontsize=8)
    a = panel(f, [0.51, 0.39, 0.40, 0.44], ((-13, 13), (-54, -18)))
    sec(a, shapes[names[0]], "XY", (0, 0, 3), (0, 1))
    sec(a, shapes[names[0]], "XY", (0, 0, 24), (0, 1), warm)
    a.text(-12, -19.9, "PLAN SECTIONS   •   Z3 AND Z24", fontsize=8, color=gray)
    dimension(a, (-6.65, -31.2), (6.65, -31.2), "13.30 ±0.04")
    dimension(a, (-3.8, -45.6), (3.8, -45.6), "7.60")
    note(
        f,
        0.06,
        0.33,
        "Machining datums",
        [
            "Upper saddle R26.03 ±0.02. Match the local Ø52 shell;",
            "select/spot the land on the actual conditioned article.",
            "Two Ø2.24 +0.04/0 holes parallel to +Y at X ±6.65, Z24.00.",
            "Spotface Ø4.18 +0.05/0 to Y−28.00 ±0.04. Deburr through bores.",
        ],
    )
    note(
        f,
        0.53,
        0.33,
        "Shoe and fork",
        [
            "The two rails are 3.20 thick. Foot underside Z1.00, top Z6.00.",
            "M4 anchor (0, −46). Slot 7.60 +0.05/0 matches the 7.20 guide.",
            "Maintain both washer-bearing lands and the transverse heel.",
            "Contour from STEP ±0.10; lands/hole location ±0.05 unless specified.",
        ],
    )
    pdf.savefig(f)
    plt.close(f)
    f = page(
        2,
        "Captive deck key and threaded carrier",
        "S2   |   One passivated 17-4PH H1150 steel blank. The original motor deck and its two floor screws are retained.",
    )
    a = panel(f, [0.06, 0.40, 0.43, 0.41], ((-11, 11), (17.1, 28)))
    # A cross-section through both deck lips, plus a registered true deck land.
    for x in (-9.8, 7.3):
        a.add_patch(
            Rectangle((x, 19.55), 2.5, 1.8, facecolor="#c3dfdc", edgecolor=blue, lw=1)
        )
    sec(a, shapes[names[1]], "XZ", (0, -19.2, 0), (0, 2))
    a.text(-10.5, 26.7, "KEY / DECK SECTION  •  Y−19.2", fontsize=8.5)
    dimension(a, (-7.25, 23), (7.25, 23), "14.500 ±0.015")
    dimension(a, (-9.1, 17.9), (9.1, 17.9), "18.20")
    a = panel(f, [0.51, 0.40, 0.43, 0.41], ((-11, 11), (-26.2, -15.7)))
    sec(a, shapes[names[1]], "XY", (0, 0, 24), (0, 1))
    sec(a, shapes[names[1]], "XY", (0, 0, 19.8), (0, 1), warm)
    a.text(-10.7, -16.2, "UPPER AND LOWER PLAN SECTIONS", fontsize=8.5)
    dimension(a, (-6.65, -25.1), (6.65, -25.1), "13.30 ±0.04")
    note(
        f,
        0.06,
        0.34,
        "Match the existing motor floor",
        [
            "Finish notch width 14.60 ±0.03 and deck thickness 1.80 ±0.03.",
            "Key end Y−17.90. Deck stop Y−17.65. Nominal end gap 0.25.",
            "Side width 14.500 ±0.015. Flange groove 1.980 ±0.025 tall.",
            "Lower lip top Z19.46; upper lip bottom Z21.44. Front Y−18.00.",
            "Gauge on the actual deck. Break sliding edges ≤0.05, clear burrs.",
        ],
    )
    note(
        f,
        0.53,
        0.34,
        "Threaded stock and service",
        [
            "Two through M2×0.4–6H taps on the same axes as S1.",
            "Major-envelope model Ø2.04 is for fit; drill and gauge to thread spec.",
            "Outer arc R23.80; lower relief R22.97 below Z20.72.",
            "Cut both flanges and throat as one piece; slot from the open edge.",
            "Minimum full-diameter stock span 2.287 mm before chamfers.",
        ],
    )
    pdf.savefig(f)
    f.savefig(REV / "Deck-key-section.png", dpi=150, facecolor="white")
    plt.close(f)
    f = page(
        3,
        "Jacket drilling and service key",
        "S0 / T1   |   Eight identical positive joints use one shared compact thumb key. AX09 keeps its original short fork.",
    )
    a = panel(f, [0.055, 0.39, 0.45, 0.43], ((-14, 14), (15, 34)))
    a.text(-13.3, 32.4, "JACKET DRILL VIEW   •   FROM −Y", fontsize=9)
    for x in (-6.65, 6.65):
        a.add_patch(plt.Circle((x, 24), 1.12, fill=False, ec=metal, lw=1.5))
        a.plot([x - 2, x + 2], [24, 24], ":", c=gray)
        a.plot([x, x], [22, 26], ":", c=gray)
    dimension(a, (-6.65, 29), (6.65, 29), "13.30 ±0.04")
    a.text(-13.2, 18.6, "Both bores Ø2.24 +0.04/0, along +Y, Z24.00 ±0.04.", fontsize=8)
    a = panel(f, [0.55, 0.39, 0.37, 0.43], ((-7.5, 7.5), (-2, 12)))
    sec(a, shapes[names[2]], "XZ", (0, 0, 0), (0, 2))
    dimension(a, (-4.8, 10.3), (4.8, 10.3), "Ø9.60")
    dimension(a, (5.9, 3.2), (5.9, 9.2), "6.0")
    note(
        f,
        0.06,
        0.32,
        "Jacket and hardware",
        [
            "Install two DIN 912 / ISO 4762 M2×8 fully threaded socket screws.",
            "Head ≤Ø3.8×2.0, socket 1.5 AF. Seat short screw-side end at Y−28.",
            "Retain the existing M4 clamp stack at Y−46. Support the pod for service.",
            "Remove swarf, verify the motor, optics and wire clearances unpowered.",
        ],
    )
    note(
        f,
        0.53,
        0.32,
        "Shared tool T1",
        [
            "Machine O1 tool steel from solid, mill regular 1.49 +0/−0.01 AF.",
            "Tip projects 3.20. Ø9.60×6.0 grip, edges 0.22 chamfer.",
            "Cut a shallow grip finish within Ø9.60, temper and verify twist.",
            "Prove the applied preload separately; T1 has no torque indication.",
        ],
    )
    pdf.savefig(f)
    plt.close(f)
