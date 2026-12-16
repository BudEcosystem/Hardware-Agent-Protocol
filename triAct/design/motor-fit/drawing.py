"""Plot the R4 motor integration dimensions and fit-test results in millimetres."""

import json
import math
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Rectangle, Polygon
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from scipy.spatial import ConvexHull

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "review"
BLUE = "#336376"
SEA = "#2f7766"
OCHRE = "#b27828"
RED = "#aa483b"
INK = "#202e32"
GREY = "#7a8d91"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8, "pdf.fonttype": 42})


def xy(u, v):
    a = math.radians(-8)
    return -15.5 - math.sin(a) * u + math.cos(a) * v, math.cos(a) * u + math.sin(a) * v


def circ(ax, p, r, c, fill=False, ls="-", lw=1, alpha=1):
    ax.add_patch(
        Circle(
            p,
            r,
            edgecolor=c,
            facecolor=c if fill else "none",
            linestyle=ls,
            linewidth=lw,
            alpha=alpha,
        )
    )


def box(ax, lo, hi, c, fill=True):
    ax.add_patch(
        Rectangle(
            lo,
            hi[0] - lo[0],
            hi[1] - lo[1],
            facecolor=c if fill else "none",
            edgecolor=c,
            lw=0.8,
            alpha=0.32 if fill else 1,
        )
    )


def dim(ax, a, b, t, offset=(0, 0.5)):
    ax.annotate(
        "",
        xy=b,
        xytext=a,
        arrowprops=dict(arrowstyle="<->", color=INK, lw=0.7, shrinkA=0, shrinkB=0),
    )
    ax.text(
        (a[0] + b[0]) / 2 + offset[0],
        (a[1] + b[1]) / 2 + offset[1],
        t,
        ha="center",
        va="bottom",
        fontsize=7,
        color=INK,
        bbox=dict(facecolor="white", edgecolor="none", alpha=0.88, pad=0.5),
    )


def label(ax, t, p, q, align="left"):
    ax.annotate(
        t,
        p,
        q,
        ha=align,
        va="center",
        color=INK,
        fontsize=7.4,
        arrowprops=dict(arrowstyle="-", lw=0.6, color=GREY),
        bbox=dict(facecolor="white", edgecolor="none", pad=1, alpha=0.92),
    )


def view(ax, lim):
    ax.set_aspect("equal")
    ax.set_xlim(*lim[:2])
    ax.set_ylim(*lim[2:])
    ax.set_axis_off()


def page(title, sub, number):
    fig = plt.figure(figsize=(11.69, 8.27), facecolor="white")
    fig.text(0.055, 0.935, title, fontsize=21, weight="bold", color=INK)
    fig.text(0.056, 0.89, sub, fontsize=10, color=BLUE)
    fig.add_artist(
        plt.Line2D(
            [0.055, 0.945], [0.86, 0.86], transform=fig.transFigure, color=GREY, lw=0.7
        )
    )
    fig.text(
        0.055,
        0.04,
        "TriAct  /  R4 motor integration     •     dimensions in mm     •     engineering fit study",
        fontsize=8,
        color=GREY,
    )
    fig.text(0.946, 0.04, number, fontsize=8, color=GREY, ha="right")
    return fig


def main():
    m = json.loads((DATA / "fit-check.json").read_text())
    with PdfPages(DATA / "motor-fit-review.pdf") as pdf:
        fig = page(
            "Motor seat and revised pinion",
            "Gemko rotary cartridge   /   MinebeaMitsumi PM15S-020, 5 V and 30 Ω winding",
            "1 / 2",
        )
        a = fig.add_axes([0.035, 0.22, 0.49, 0.60])
        view(a, (-34, 33, -34, 33))
        a.text(
            -30,
            30,
            "PLAN  /  looking down the output spindle",
            weight="bold",
            color=INK,
        )
        circ(a, (0, 0), 26, GREY, lw=1.3)
        circ(a, (0, 0), 23.85, GREY, ls="--", lw=0.8)
        circ(a, (0, 0), 23.30, OCHRE, lw=1.1)
        a.add_patch(
            Rectangle((-7.3, -24.3), 14.6, 6.65, facecolor="white", edgecolor="none")
        )
        a.plot(
            [-7.3, -7.3, 7.3, 7.3], [-22.1, -17.65, -17.65, -22.1], color=OCHRE, lw=1.1
        )
        al = np.linspace(0, 2 * np.pi, 64, endpoint=False)
        outline = np.vstack(
            [
                np.c_[7.5 * np.cos(al), 7.5 * np.sin(al)],
                [[u, v] for u in (-11.5, 11.5) for v in (-1.7, 1.7)],
            ]
        )
        pp = outline[ConvexHull(outline).vertices]
        a.add_patch(
            Polygon(
                [xy(u, v) for u, v in pp],
                closed=True,
                facecolor="#e3eaf0",
                edgecolor=BLUE,
                lw=1.1,
            )
        )
        circ(a, (-15.5, 0), 7.5, BLUE)
        circ(a, (-15.5, 0), 3, OCHRE, ls="--")
        circ(a, (-15.5, 0), 4.25, OCHRE)
        circ(a, (0, 0), 11.25, GREY, ls="--")
        circ(a, (0, 0), 6.65, SEA, ls="-.")
        for u in (-10, 10):
            circ(a, xy(u, 0), 1.10, INK)
        for ang in (30, 150):
            circ(
                a,
                (
                    21.7 * math.cos(math.radians(ang)),
                    21.7 * math.sin(math.radians(ang)),
                ),
                0.90,
                INK,
            )
        for u in (-3, -1, 1, 3):
            a.plot(
                [xy(u, 7.45)[0], xy(u, 8.35)[0]],
                [xy(u, 7.45)[1], xy(u, 8.35)[1]],
                color=OCHRE,
                lw=1.6,
            )
        a.plot([-15.5, -15.5], [1.5, -14], color=GREY, lw=0.45)
        a.plot([0, 0], [1.5, -14], color=GREY, lw=0.45)
        dim(a, (-15.5, -13), (0, -13), "15.50")
        label(a, "Ø52 external shell", (18.5, 18.2), (8, 26))
        label(a, "Ø15 can", (-21.5, 4), (-31, 16))
        label(a, "20.0 ±0.2\near centers", xy(-10, 0), (-31, -17))
        label(a, "2 × Ø1.8 rear mounts\non Ø43.4 circle", (18.8, 10.85), (8, 16))
        label(a, "Ø46.60 floor with\nstay clearance", (13, -19.3), (8, -27))
        b = fig.add_axes([0.525, 0.24, 0.44, 0.55])
        view(b, (-33, 9, 15, 49))
        b.text(-32, 47.8, "AXIAL STACK  /  side elevation", weight="bold", color=INK)
        box(b, (-23, 29.8), (-8, 41), BLUE)
        box(b, (-21.6, 29), (-9.4, 29.8), BLUE)
        box(b, (-18.5, 28.50), (-12.5, 29), BLUE)
        box(b, (-16.25, 24.50), (-14.75, 29), INK)
        box(b, (-20.25, 25.45), (-10.75, 28.25), OCHRE)
        box(b, (-11.75, 26), (4.8, 28.8), GREY)
        box(b, (-23.3, 19.55), (-8.89, 21.35), OCHRE)
        box(b, (-6.65, 28.85), (6.65, 36.50), SEA)
        box(b, (-7.65, 37), (7.65, 37.65), GREY)
        b.axvline(-15.5, color=GREY, ls=":", lw=0.5)
        b.axvline(0, color=GREY, ls=":", lw=0.5)
        dim(b, (-25.0, 29), (-25.0, 41), "12 max", (-2, 0))
        label(b, "Face  Z 29.00", (-18, 29), (-30, 31))
        label(b, "2.25 gear-face overlap", (-11.2, 27.1), (-30, 23))
        label(b, "Floor  Z 19.55–21.35", (-15.8, 20), (-31, 17.4))
        label(b, "Encoder\nZ 37.00–37.65", (-2.5, 37.4), (0.4, 43.1))
        label(b, "Clutch sweep\nthrough Z 36.50", (0.4, 33), (0.8, 32.2))
        fig.text(
            0.056, 0.164, "Motor shaft and pilot", weight="bold", fontsize=10, color=INK
        )
        fig.text(
            0.056,
            0.128,
            "Shaft Ø1.50 (+0/−0.01), pilot Ø6.00 (+0/−0.10), pilot projection 0.50. Trial pinion bore Ø1.53, seat pilot bore Ø6.20.",
            fontsize=9,
            color=INK,
        )
        fig.text(
            0.056,
            0.097,
            "Illustrated shaft projection is 4.50. Accept 3.55–7.35 from the agreed flange datum for full gear coverage and 0.30 floor clearance.",
            fontsize=9,
            color=INK,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Terminal clearance and assembly access",
            "Inspection of the proposed fit against the retained R4 geometry",
            "2 / 2",
        )
        ax = fig.add_axes([0.045, 0.25, 0.44, 0.58])
        view(ax, (-13, 0.5, -8, 8))
        ax.text(-12.5, 7, "TERMINAL DETAIL  /  XY projection", weight="bold", color=INK)
        circ(ax, (0, 0), 6.65, SEA, lw=1.6)
        circ(ax, (0, 0), 7.65, GREY, ls="--")
        for u in (-3, -1, 1, 3):
            start = xy(u, 7.40)
            alter = xy(u, 8.35)
            end = xy(u, 9.50)
            ax.plot(
                *np.array([start, alter]).T, color=OCHRE, lw=4, solid_capstyle="butt"
            )
            ax.plot(*np.array([alter, end]).T, color=RED, lw=2, ls="--")
        ax.plot([], [], color=SEA, label="Collar sweep, Ø13.30")
        ax.plot([], [], color=GREY, ls="--", label="Encoder wheel, Ø15.30")
        ax.plot([], [], color=OCHRE, lw=3, label="Conditional terminal, +0.85")
        ax.plot([], [], color=RED, ls="--", label="Catalog maximum, +2.00")
        ax.legend(loc="lower left", frameon=False, fontsize=7.5)
        figs = [
            (
                "Stock terminal envelope",
                "At +0.80 mm clutch lift, terminals 2–4 intersect the moving flange.\nOne mesh witness is (−6.649, −0.022, 34.396).",
            ),
            (
                "Proposed formed or prewired termination",
                f"Four Ø0.47 leads meet their own terminals. The nominal clearance\nfrom the entire collar swept cylinder is {m['minimum_conservative_collar_sweep_gap_mm']:.3f} mm. Solder and tolerance consume it.",
            ),
            (
                "Gear and print checks",
                f"The 17T/45T pair retained {m['proposed_gear']['minimum_sampled_xy_flank_gap_mm']:.3f} mm minimum sampled flank gap across\n97 phases. Both STL coupons sliced as single manifold solids.",
            ),
            (
                "Assembly order",
                "Fit the two rear spacers and M1.6 anchors. Seat the flanged motor\non the pilot, route the four leads and fit the two M2 top screws.\nInstall the upper bearing spider, shell and handwheel afterward.",
            ),
            (
                "Bench decision",
                "Qualify terminal variant, shaft engagement, gear retention, free\nmanual release and hot loaded output torque before powering a stand.",
            ),
        ]
        for i, (title, body) in enumerate(figs):
            y = 0.78 - i * 0.135
            fig.text(0.50, y, title, weight="bold", fontsize=10.2, color=INK)
            fig.text(
                0.50,
                y - 0.026,
                body,
                fontsize=8.5,
                color=INK,
                va="top",
                linespacing=1.5,
            )
        fig.text(
            0.057,
            0.115,
            "Source: MinebeaMitsumi PM15S-020 catalog p. 21. The drawing leaves the shaft projection variable and gives terminal protrusion as a maximum.",
            fontsize=8,
            color=GREY,
        )
        fig.text(
            0.057,
            0.087,
            "The manufacturer’s torque curves cover constant-voltage L293D operation. Measured shaft and knob torque remain required for this chopper design.",
            fontsize=8,
            color=GREY,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    main()
