"""Draw the machined standoff and the ring in millimetres for prototype inspection."""

from pathlib import Path
import argparse
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Rectangle
from matplotlib.backends.backend_pdf import PdfPages


def draw(folder):
    with PdfPages(folder / "mount-inspection.pdf") as pdf:
        fig, ax = plt.subplots(figsize=(11.7, 8.3), layout="constrained")
        ax.set_aspect("equal")
        ax.axis("off")
        ax.set(xlim=(-6, 149), ylim=(-33, 46))
        fig.suptitle(
            "TA90-A    |    Joint mount 1    |    Male-ended standoff", fontsize=19
        )

        def rect(x, y, w, h, **kwargs):
            ax.add_patch(Rectangle((x, y), w, h, **kwargs))

        rect(0, -6, 97, 12, fc="#a8c7d0", ec="#293e4a")
        rect(0, -2.5, 15, 5, fc="white", ec="#293e4a", ls="--")
        rect(81, 5, 12, 1, fc="white", ec="#293e4a")
        rect(81, -6, 12, 1, fc="white", ec="#293e4a")
        rect(97, -2.25, 0.8, 4.5, fc="#a8c7d0", ec="#293e4a")
        rect(97.8, -3, 7.7, 6, fc="#8babb9", ec="#293e4a", hatch="//")
        ax.axhline(0, c="#54737e", lw=0.5, ls="-.")

        def label(text, xy, xytext):
            ax.annotate(
                text,
                xy=xy,
                xytext=xytext,
                va="center",
                fontsize=10,
                arrowprops=dict(arrowstyle="->", color="#42616b"),
            )

        label("M6 × 1 blind tap\n12 full thread, Ø5 drill ≥15 deep", (5, 2.5), (0, 22))
        label("Two 10 AF flats\n12 long, start 81 from rear", (85, 5), (56, 22))
        label("Upper M6 × 1\n8.5 projection including relief", (102, 3), (106, 17))
        label("Ø4.5 × 0.8 thread relief", (97.4, -2.25), (105, -15))
        ax.annotate("", (0, -15), (97, -15), arrowprops=dict(arrowstyle="<->"))
        ax.text(48.5, -14, "97 shoulder to shoulder", ha="center")
        ax.text(
            0,
            -26,
            "Stock Ø12 steel. Deburr the seating shoulders. Inspect the lower tap, upper thread, flats and shoulder span.\nGauge actual threads. STEP uses simplified thread diameters. Material grade, finish and fastening torque await load qualification.",
            fontsize=10,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(11.7, 8.3), layout="constrained")
        ax.set_aspect("equal")
        ax.axis("off")
        fig.suptitle(
            "TA90-A    |    Joint mount 1    |    Mount ring, motor-side view",
            fontsize=19,
        )
        ax.set(xlim=(-83, 195), ylim=(-82, 83))
        for r, color in ((76, "#a8c7d0"), (54.04, "white")):
            ax.add_patch(Circle((0, 0), r, fc=color, ec="#293e4a"))
        for radius, count, phase, bore, color in (
            (68, 4, 45, 2.5, "#00606b"),
            (59, 6, 0, 2.1, "#9d542d"),
        ):
            for angle in np.deg2rad(phase + np.arange(count) * 360 / count):
                ax.add_patch(
                    Circle(
                        (radius * np.cos(angle), radius * np.sin(angle)),
                        bore,
                        fc="white",
                        ec=color,
                        lw=1.5,
                    )
                )
        ax.text(82, 72, "Ring 6061-T6 aluminium", fontsize=15, weight="bold")
        ax.text(
            82,
            56,
            "Ø152 outside    Ø108.08 bore    10 thick\n\n4 × M6 × 1 through, Ø136 PCD, at 45°\n6 × M5 × 0.8 through, Ø118 PCD, at 0°\n\nMotor face is the inspection datum.\nWith the posts seated from below, probe\nall four stud tips against that face.\nNominal recess is 1.50 mm.\n\nAt the rear plate, the M6 × 20 screw passes\nthrough a 1.6 washer and 10 mm plate.\nNominal penetration is 8.4 mm.\n\nRelease needs measured seating, preload,\nthread capacity and retention after cycling.",
            va="top",
            fontsize=11,
            linespacing=1.35,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    draw(p.parse_args().out)
