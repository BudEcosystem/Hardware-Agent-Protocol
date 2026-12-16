"""Dimensioned prototype drawings for the flag, repeated sensor yoke and bench installation."""

from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Polygon
from coupon_sheet import rect, circle, dimension, INK, METAL

HERE = Path(__file__).resolve().parent


def page(title, sub):
    f = plt.figure(figsize=(11.69, 8.27))
    f.text(0.06, 0.935, title, fontsize=21, color=INK)
    f.text(0.06, 0.897, sub, fontsize=10, color=INK)
    f.text(
        0.06,
        0.045,
        "TriAct  /  TA90-A     •     Indexing fixture  •  Mechanical B / electrical D     •     Dimensions in mm",
        fontsize=8,
        color=INK,
    )
    return f


def view(fig, position, x, y):
    ax = fig.add_axes(position, xlim=x, ylim=y, aspect="equal")
    ax.axis("off")
    return ax


def note(f, y, text):
    f.text(0.07, y, text, fontsize=10, color=INK, linespacing=1.55, va="top")


def export():
    with PdfPages(HERE / "cad/drawings.pdf") as pdf:
        f = page(
            "Radial indexing flag",
            "One-piece 6061-T6  •  Top and radial views  •  Origin at mating-face center",
        )
        ax = view(f, [0.06, 0.46, 0.88, 0.39], (-62, 181), (-60, 65))
        circle(ax, 0, 0, 96, METAL)
        circle(ax, 0, 0, 18)
        for a in np.radians([45, 135, 225, 315]):
            circle(ax, 40 * np.cos(a), 40 * np.sin(a), 6.6)
        rect(ax, 20, -12, 140, 24)
        rect(ax, 159, -3, 10, 6)
        circle(ax, 150, 0, 5)
        ax.plot([-49, 171], [0, 0], ls="-.", lw=0.55, color=INK)
        dimension(ax, (0, 38), (150, 38), "150 to bore center")
        dimension(ax, (0, -51), (169, -51), "169 to nose")
        ax = view(f, [0.08, 0.34, 0.84, 0.13], (-62, 181), (-5, 29))
        rect(ax, -48, 0, 96, 10)
        rect(ax, 20, 10, 149, 8)
        ax.text(61, 19.5, "Blade plane z = 10 to 18", fontsize=8, color=INK)
        note(
            f,
            0.31,
            "Flange Ø96 × 10. Through bore Ø18. Rear pilot pocket Ø48.08 × 2.25 deep.\nFour Ø6.6 through holes on Ø80 PCD at 45° + 90° intervals. Four rear Ø4.02 key pockets\non Ø68 PCD at 0° + 90° intervals, 4.5 deep. Web starts at x = 20, width 24 to x = 160.\nOuter tab spans x = 159…169, width 6 centered on y = 0. Aperture Ø5 through at (150, 0).\nEvaluate bore location, tab width and edge finish on the first article. Optical trials include ±0.5 lateral setup error.",
        )
        pdf.savefig(f)
        plt.close(f)
        f = page(
            "Station yoke and bench base",
            "Two identical yokes  •  Section through beam axes  •  Plate top defines world z = 0",
        )
        ax = view(f, [0.04, 0.34, 0.46, 0.53], (125, 211), (-15, 204))
        rect(ax, 173, 0, 30, 8)
        rect(ax, 181, 8, 12, 181)
        rect(ax, 136, 160, 47, 5)
        rect(ax, 136, 184, 47, 5)
        for x in (150, 164):
            ax.plot([x, x], [145, 201], "--", color=INK, lw=0.8)
        dimension(ax, (133, 165), (133, 184), "19", True)
        dimension(ax, (150, 198), (164, 198), "14")
        ax.text(140, 147, "R150 bore / R164 web", fontsize=7, color=INK)
        ax = view(f, [0.48, 0.38, 0.48, 0.43], (-103, 225), (-99, 144))
        rect(ax, -85, -85, 295, 215)
        circle(ax, 0, 0, 96)
        circle(ax, 0, 0, 48)
        for x in (-73, 198):
            for y in (-73, 118):
                circle(ax, x, y, 6.6)
        for a in (-15, 30):
            t = np.radians(a)
            rot = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
            foot = np.array([[173, -18], [203, -18], [203, 18], [173, 18]]) @ rot.T
            ax.add_patch(Polygon(foot, facecolor="white", edgecolor=INK))
            for y in (-12, 12):
                x0, y0 = rot @ [188, y]
                circle(ax, x0, y0, 5)
            x0, y0 = rot @ [160, 0]
            ax.plot([0, x0], [0, y0], ls="--", lw=0.7, color=INK)
            ax.text(x0 - 35, y0 + 6, f"{a:+d}°", fontsize=9, color=INK)
        note(
            f,
            0.315,
            "Yoke radial coordinates from spindle axis. Foot r = 173…203, width 36, thickness 8. Upright r = 181…193, width 16.\nArms r = 136…183, width 16, at z = 160…165 and 184…189. Two M4 × 0.7 taps per arm at R150 and R164.\nSet fiber faces flush to the gap. Locknuts sit outside the gap. Foot holes Ø6.6 at (188, ±12).\nBase extents x = −85…210 and y = −85…130. Thickness 12. Anchor holes Ø6.6 at x = −73, 198 and y = −73, 118.\nTap M6 for the yoke feet at the indicated installation rotations. Base pilot, diamond key and Ø80 PCD match TA90-A.",
        )
        pdf.savefig(f)
        plt.close(f)
        f = page(
            "Supervised through-beam wiring",
            "Electrical revision D  •  Repeat the circuit once for each of the four light-on PNP outputs",
        )
        ax = view(f, [0.06, 0.46, 0.88, 0.40], (0, 195), (0, 64))
        for x, w, label in [
            (1, 38, "E3X-HD41"),
            (49, 38, "FIELD PCB"),
            (107, 38, "CABINET PCB"),
            (157, 36, "EL3068"),
        ]:
            rect(ax, x, 7, w, 48)
            ax.text(x + w / 2, 48, label, ha="center", fontsize=9, color=INK)
        for x, y, msg in [
            (3, 34, "Brown   +24 V"),
            (3, 22, "Black   PNP"),
            (3, 11, "Blue      0 V"),
            (51, 34, "2    +24 V"),
            (51, 22, "3    PNP"),
            (73, 14, "1"),
            (109, 14, "1"),
            (123, 34, "2    0 V"),
            (123, 22, "3    AI"),
            (160, 34, "Power 0 V"),
            (160, 22, "Input"),
        ]:
            ax.text(x, y, msg, fontsize=8, color=INK)
        for y in (35, 23):
            ax.plot([39, 49], [y, y], color=INK, lw=1)
            ax.plot([145, 157], [y, y], color=INK, lw=1)
        ax.plot([87, 107], [15, 15], color=INK, lw=1.7)
        ax.text(97, 17, "signal", ha="center", fontsize=8)
        note(
            f,
            0.43,
            """Use one protected 21.6–26.4 V field supply. Return all amplifier blue leads, cabinet pin 2 and the EL3068
0 V power contact to the same reference. Mount each FIELD board at the amplifier output. Run its pin 1 to pin 1 of
the matching CABINET board. Keep the cabinet divider beside its analogue terminal. Label both boards before wiring.""",
        )
        note(
            f,
            0.30,
            """EL3068 assignments (channel / physical terminal point): A web 1 / 1, A aperture 2 / 5, B web 3 / 2, B aperture 4 / 6.
FIELD R1 = 4.7 kΩ, R2/R4 = 750 Ω each, R3/R5 unpopulated. CABINET R1 = 3.3 kΩ, R2/R4 = 4.99 kΩ, R3/R5 = 7.87 kΩ each.
R1 joins pins 1–2. R2 and R4 are in series across pins 1–3. R3 and R5 are parallel across pins 2–3.""",
        )
        note(
            f,
            0.17,
            """Settled input windows: dark 1.90–3.10 V, light 3.65–5.57 V. All other values invalidate the reading.
At park all four are light. At a registered station only its web is dark. Verify the terminal configuration and the
installed response to a broken conductor at both stations before commissioning. Drawing shows one channel.""",
        )
        pdf.savefig(f)
        plt.close(f)


if __name__ == "__main__":
    export()
