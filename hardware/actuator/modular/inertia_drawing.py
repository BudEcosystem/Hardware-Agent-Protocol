"""Dimensioned inspection views for the two machined parts of the added-inertia bench."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle
import numpy as np

OUT = Path(__file__).resolve().parent / "generated/inertia-bench"


def page(title):
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.06, 0.92, title, fontsize=21, weight="bold")
    fig.text(
        0.06,
        0.876,
        "TA90-A  /  spindle calibration fixture  /  dimensions in mm",
        fontsize=10,
    )
    return fig


def view(fig, box, xlim, ylim):
    ax = fig.add_axes(box, aspect="equal", xlim=xlim, ylim=ylim)
    ax.axis("off")
    return ax


def hole(ax, x, y, d):
    ax.add_patch(Circle((x, y), d / 2, fill=False, lw=0.9, ec="#213c50"))


def note(fig, y, text):
    fig.text(0.06, y, text, va="top", fontsize=10, linespacing=1.65)


def main():
    with PdfPages(OUT / "inspection.pdf") as pdf:
        fig = page("Balanced rotor bar")
        ax = view(fig, [0.045, 0.45, 0.91, 0.34], (-370, 370), (-80, 90))
        ax.add_patch(Rectangle((-345, -48), 690, 96, fc="#e5eef1", ec="#213c50"))
        ax.axhline(0, ls="-.", lw=0.5)
        ax.axvline(0, ls="-.", lw=0.5)
        for x in (-305, -205, -90, 90, 205, 305):
            hole(ax, x, 0, 14)
            hole(ax, x, -23, 5)
            hole(ax, x, 23, 5)
            ax.text(x, 58, f"{x:+}", ha="center", fontsize=10)
        for i in range(4):
            t = np.radians(45 + 90 * i)
            x, y = 40 * np.cos(t), 40 * np.sin(t)
            hole(ax, x, y, 6.6)
            hole(ax, x, y, 11)
            t = np.radians(90 * i)
            hole(ax, 34 * np.cos(t), 34 * np.sin(t), 4.02)
        hole(ax, 0, 0, 18)
        hole(ax, 0, 0, 48.08)
        ax.text(
            0,
            -72,
            "Plan, upper face. X station coordinates relative to pilot axis.",
            ha="center",
        )
        note(
            fig,
            0.431,
            "Machine 1 from 6061-T6. Finish 690 × 96 × 14. Center datum is the axis of the lower pilot recess.\n"
            "Central bore Ø18 through. Lower Ø48.08 pilot recess 2.25 deep. Four Ø4.02 blind key holes 4.5 deep\n"
            "on Ø68 PCD at 0°, 90°, 180°, 270°. Four Ø6.6 through on Ø80 PCD starting at 45°, spaced 90° apart.\n"
            "Upper screw counterbores Ø11 × 4 deep. Inspect TA90 face using the common interface drawing.\n"
            "Six top registers Ø14.000 to 14.018 × 3.50 deep at Y0. At each X station tap M6 × 1 through at Y±23.\n"
            "Proposed center position tolerance ±0.05 per coordinate. Measure actual pair radii to ±0.08 or better.\n"
            "Deburr, keep lower seating face and register shoulders flat within 0.05. Weigh the completed rotating tare.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page("Travelling reference mass")
        ax = view(fig, [0.06, 0.44, 0.42, 0.35], (-54, 54), (-49, 50))
        hole(ax, 0, 0, 80)
        hole(ax, 0, 0, 13.98)
        for y in (-23, 23):
            hole(ax, 0, y, 6.6)
            hole(ax, 0, y, 11)
        ax.axvline(0, ls="-.", lw=0.5)
        ax.axhline(0, ls="-.", lw=0.5)
        ax.text(0, -47, "Plan  /  outside Ø80", ha="center")
        ax = view(fig, [0.52, 0.44, 0.39, 0.35], (-47, 47), (-12, 61))
        ax.add_patch(Rectangle((-40, 0), 80, 48, fc="#e5eef1", ec="#213c50"))
        ax.add_patch(Rectangle((-6.99, -3), 13.98, 3, fc="#e5eef1", ec="#213c50"))
        ax.text(0, 53, "48 body height", ha="center")
        ax.text(0, -10, "Lower locating boss  /  3 high", ha="center")
        note(
            fig,
            0.40,
            "Machine 2 interchangeable blocks from steel. Body Ø80 × 48. Lower boss Ø13.970 to 13.990 × 3.00.\n"
            "Two Ø6.6 through at X0, Y±23. Top counterbores Ø11 × 7 deep. Keep boss concentric to body within 0.05.\n"
            "Each M6 × 50 socket screw seats 41 above the underside and engages the bar by 9 nominal.\n"
            "Use the same two weighed block-and-screw sets throughout. Record each mass, center position and uncertainty.\n"
            "Install symmetrically at ±90, ±205 or ±305. Verify both pilots seat and fasteners retain before powered tests.\n"
            "The 690 × 96 bar sweeps a Ø697 envelope. Guard the rotating assembly. Mount, retention and drive commissioning\n"
            "need physical qualification. Work in the low-angle test range from the acquisition sheet.",
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = page("Independent torque reference")
        for index, (r, x) in enumerate(((90, 305), (305, 205))):
            ax = view(
                fig, [0.07 + 0.46 * index, 0.405, 0.40, 0.41], (-380, 420), (-500, 530)
            )
            ax.add_patch(Rectangle((-345, -48), 690, 96, fc="#e5eef1", ec="#213c50"))
            for center in (-r, r):
                hole(ax, center, 0, 80)
            hole(ax, 0, 0, 48)
            for y in (-427, 473):
                ax.plot([x, x], [23, y], "--", color="#09766d", lw=1.4)
                ax.plot(x, y, "s", color="#213c50", markersize=5)
            ax.plot(x, 23, "o", color="#a44e1c", markersize=5)
            ax.set_title(f"Masses at ±{r}   /   eye X{x}", fontsize=12)
        note(
            fig,
            0.39,
            "Top view at index. Fit the line pivot to the unused M6 hole at Y +23. Apply one line at a time.\n"
            "For reference masses at ±90 or ±205 use X +305. For masses at ±305 use X +205.\n"
            "Opposite stationary tie points share the eye X and lie at Y +473 and −427. Survey pivot centers under load.\n"
            "Use a coplanar tension line and a calibrated inline force channel. Record signed current, force, angle and time.\n"
            "Repeat five steady 1.4° cycles at 0.8 Hz on each side. Monitor tension and compare both output trajectories.\n"
            "Remove the line and its rotating fittings for the added-inertia sweep. Qualify the pivot, anchor, guarding,\n"
            "line clearance and parasitic torque on the installed first article before powered acquisition.",
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    main()
