"""Print the fixture drawing, metrology sequence and blank acquisition sheet."""

import csv
from itertools import product
import json

import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle

from coupon_fit import OUT, FIELDS, nominal_profiles

INK = "#243b46"
METAL = "#cadce1"
ACCENT = "#ad5529"


def rect(ax, x, y, w, h, fill=METAL):
    ax.add_patch(Rectangle((x, y), w, h, fc=fill, ec=INK, lw=0.9))


def circle(ax, x, y, d, fill="white"):
    ax.add_patch(Circle((x, y), d / 2, fc=fill, ec=INK, lw=0.9))


def dimension(ax, p, q, label, vertical=False):
    ax.annotate(
        "",
        q,
        p,
        arrowprops=dict(arrowstyle="<->", color=INK, lw=0.7, shrinkA=0, shrinkB=0),
    )
    ax.text(
        (p[0] + q[0]) / 2 + (2 if vertical else 0),
        (p[1] + q[1]) / 2 + (0 if vertical else 2),
        label,
        ha="left" if vertical else "center",
        va="center" if vertical else "bottom",
        fontsize=8,
        color=INK,
    )


def canvas(title, sub):
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(0.06, 0.92, title, fontsize=21, color=INK)
    fig.text(0.06, 0.872, sub, fontsize=10, color=INK)
    return fig


def setup_axes(fig, bounds, xlim, ylim, title):
    ax = fig.add_axes(bounds)
    ax.set(xlim=xlim, ylim=ylim, aspect="equal", title=title)
    ax.axis("off")
    return ax


def drawing(pdf):
    fig = canvas(
        "Three-point cable and sleeve fixture",
        "Assembly CB1   /   dimensions in mm   /   bench reference at bed centre, Z0 underneath",
    )
    ax = setup_axes(
        fig, [0.04, 0.41, 0.52, 0.41], (-108, 108), (-55, 55), "Bed drilling plan"
    )
    rect(ax, -90, -35, 180, 70)
    for x, y in product((-50, -40, -30, 30, 40, 50), (-27, 27)):
        circle(ax, x, y, 4.2)
    for x, y in product((-78, 78), (-27, 27)):
        circle(ax, x, y, 6.6)
    dimension(ax, (-90, -44), (90, -44), "180")
    dimension(ax, (95, -35), (95, 35), "70", True)
    ax = setup_axes(
        fig, [0.56, 0.38, 0.4, 0.44], (-100, 100), (-8, 126), "Elevation at 100 mm span"
    )
    rect(ax, -90, 0, 180, 12)
    for x in (-50, 50):
        rect(ax, x - 8, 12, 16, 40)
        circle(ax, x, 46, 14)
    rect(ax, -85, 53, 170, 12, "#e9c6ae")
    rect(ax, -8, 66, 16, 40)
    circle(ax, 0, 72, 14)
    dimension(ax, (-50, 25), (50, 25), "100 between support axes")
    dimension(ax, (57, 12), (57, 46), "34", True)
    ax.text(11, 91, "Force stand mounts\nto M6 nose thread", fontsize=9)
    fig.text(0.06, 0.32, "Bed and supports", fontsize=13, color=INK)
    fig.text(
        0.06,
        0.267,
        "Bed 180 × 70 × 12. Four Ø6.6 through holes at X ±78, Y ±27. Twelve M5 × 0.8 through taps at X ±30, ±40, ±50 and Y ±27.",
        fontsize=9,
    )
    fig.text(
        0.06,
        0.22,
        "Locate both supports on the same index. Check actual loaded contact positions optically. Hole position target ±0.10 mm and bed flatness target 0.05 mm.",
        fontsize=9,
    )
    fig.text(
        0.06,
        0.173,
        "Use three identical 6061-T6 yokes. Invert the third on a calibrated vertical force stand. At Ø12 and zero travel the support and nose axes are Z46 and Z72.",
        fontsize=9,
    )
    fig.text(
        0.06,
        0.126,
        "Machining models show tap minor diameters. Thread callouts govern. Deburr and clean roller surfaces, then check axle play and rotation under load.",
        fontsize=9,
    )
    fig.text(
        0.06,
        0.079,
        "Machining targets are proposed. Measure the assembled fixture and keep its calibration record with the specimen data.",
        fontsize=9,
    )
    pdf.savefig(fig)
    plt.close(fig)

    fig = canvas(
        "Roller cartridge and axle",
        "One design for all three stations   /   axial dimensions in mm   /   fixture BOM lists the force stand and optical instruments",
    )
    ax = setup_axes(
        fig, [0.05, 0.39, 0.51, 0.41], (-44, 44), (-8, 54), "Yoke end view along X"
    )
    rect(ax, -33, 0, 66, 6)
    for y in (-21, 15):
        rect(ax, y, 6, 6, 34)
    rect(ax, -14, 27, 28, 14, "white")
    rect(ax, -21, 31, 42, 6, "#91abb5")
    rect(ax, -24, 29.5, 3, 9)
    rect(ax, 21, 32, 7, 4)
    dimension(ax, (-33, -5), (33, -5), "66")
    dimension(ax, (-15, 22), (15, 22), "30 clear")
    dimension(ax, (24, 0), (24, 34), "34", True)
    ax = setup_axes(
        fig, [0.6, 0.39, 0.34, 0.41], (-25, 25), (-8, 52), "Yoke side view along Y"
    )
    rect(ax, -8, 0, 16, 40)
    circle(ax, 0, 34, 6.1)
    dimension(ax, (-8, -5), (8, -5), "16")
    dimension(ax, (12, 0), (12, 40), "40", True)
    lines = [
        "Yoke flange 16 × 66 × 6. Cheeks each 6 thick from Y −21 to −15 and +15 to +21. Ream both Ø6.10 bores in one setup.",
        "Two Ø5.5 clearance holes in the flange at X0, Y ±27. Tap M6 × 1 at X0, Y0. M5 × 16 socket heads retain the two lower yokes.",
        "Roller Ø14 × 28, smooth bore Ø6.15. Axle Ø6 × 42 shoulder with integral Ø9 × 3 head and M4 × 0.7 × 7 threaded tail.",
        "Use an M4 washer and nut at the tail. Confirm 1 mm nominal side float at each roller end. Check the nose contacts at midspan.",
        "The 25 N shaft calculation gives 0.00191 mm deflection for a 36 mm simple span. Optical travel measures specimen deflection directly.",
    ]
    for i, line in enumerate(lines):
        fig.text(0.06, 0.32 - i * 0.049, line, fontsize=9, color=INK)
    pdf.savefig(fig)
    plt.close(fig)


def optical_target():
    # Physical PDF coordinates are millimetres at 100% print scale.
    fig = plt.figure(figsize=(210 / 25.4, 148 / 25.4))
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, 210), ylim=(0, 148), aspect="equal")
    ax.axis("off")
    ax.text(
        10,
        137,
        "Coupon camera datum and independent scale witness",
        fontsize=14,
        color=INK,
    )
    ax.text(
        10,
        129,
        "Nominal 1:1 artwork. Measure finished spacings with a traceable reference before use.",
        fontsize=9,
    )
    x0, y0 = 105, 100
    for x in (-60, 0, 60):
        for y in (-11, 11):
            ax.add_patch(Circle((x0 + x, y0 - y), 0.48, color="#bf25b2"))
    ax.add_patch(
        Rectangle((x0 - 65, y0 - 15), 130, 30, fill=False, edgecolor=INK, lw=0.5)
    )
    ax.text(
        10,
        73,
        "Camera datum   •   six optical spots at X −60, 0, +60 and Y −11, +11 mm.",
        fontsize=9,
    )
    ax.text(
        10,
        67,
        "Leave the centre clear for the camera view. Bias and spot shape must be checked after assembly.",
        fontsize=9,
    )
    for x in (-10, 10):
        ax.add_patch(Circle((x0 + x, 50), 0.48, color="#164fcb"))
    ax.add_patch(Rectangle((x0 - 13, 47), 26, 6, fill=False, edgecolor=INK, lw=0.5))
    ax.text(
        10,
        38,
        "Separate scale witness   •   20.00 mm centre distance. Mount at the observed coupon surface depth.",
        fontsize=9,
    )
    ax.text(
        10,
        32,
        "The simulation places its midpoint at X0, Y −8.5 mm. Keep both blue spots visible and out of the stroke.",
        fontsize=9,
    )
    ax.text(
        10,
        19,
        "Camera coordinates increase downward in Y. Confirm target dimensions after printing or fabrication.",
        fontsize=9,
    )
    fig.savefig(OUT / "optical-target.pdf")
    plt.close(fig)


def plan():
    path = OUT / "acquisition-plan.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "specimen",
                "stage",
                "clock_deg",
                "direction",
                "repeat",
                "nominal_support_span_mm",
                "nominal_left_station_mm",
                "target_travel_mm",
            ]
        )
        for name, p in nominal_profiles().items():
            size = p["section_mm"][-1][0]
            for stage in ("bare", "sleeved"):
                for L in (100, 80, 60):
                    for start, clock, n in product(
                        ([8] if stage == "bare" else [8, size - L - 5]), (0, 90), (1, 2)
                    ):
                        for direction, targets in (
                            ("loading", (0.8, 1.6, 2.4)),
                            ("unloading", (2.4, 1.6, 0.8)),
                        ):
                            for d in targets:
                                w.writerow(
                                    [name, stage, clock, direction, n, L, start, d]
                                )
    with (OUT / "blank-readings.csv").open("w", newline="") as f:
        csv.writer(f).writerow(FIELDS)
    (OUT / "nominal-profiles.json").write_text(
        json.dumps(nominal_profiles(), indent=2) + "\n"
    )


if __name__ == "__main__":
    with PdfPages(OUT / "fixture-drawing.pdf") as pdf:
        drawing(pdf)
    optical_target()
    plan()
