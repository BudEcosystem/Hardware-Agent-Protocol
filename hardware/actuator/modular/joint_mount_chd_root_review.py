"""Generate the installation worksheet and six-span routing schedule from the reviewed design."""

import csv
import json
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Arc
from PIL import Image

from joint_mount_chd_root_cable import DEST, LEADS, DEFAULT_RADIUS
from joint_mount_chd_middle_cable import DEST as MIDDLE

TEAL = "#23585e"
INK = "#18333a"
GRAY = "#50636a"


def page(title, subtitle):
    fig = plt.figure(figsize=(11.69, 8.27), facecolor="white")
    fig.text(0.055, 0.927, title, fontsize=23, color=INK, weight="bold")
    fig.text(0.055, 0.884, subtitle, fontsize=11, color=GRAY)
    return fig


def picture(fig, rect, path):
    ax = fig.add_axes(rect)
    image = Image.open(path).convert("RGBA")
    background = Image.new("RGBA", image.size, "#24353b")
    background.alpha_composite(image)
    ax.imshow(background.convert("RGB"))
    ax.axis("off")


def routing_schedule():
    with (MIDDLE / "routing-schedule.csv").open() as f:
        old = list(csv.reader(f))
    with (DEST / "routing-schedule.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(old[0])
        for lead in LEADS:
            writer.writerow(
                [
                    f"J{lead.lane}",
                    "J1 +Z",
                    "J2 -Z",
                    lead.lane,
                    lead.length,
                    90,
                    270,
                    DEFAULT_RADIUS,
                    lead.departure,
                    lead.arrival,
                    lead.source_yaw,
                    lead.target_yaw,
                ]
            )
        writer.writerows(old[1:])


def run():
    routing_schedule()
    gauge = json.loads((DEST / "gauge-readback.json").read_bytes())
    with PdfPages(DEST / "installation-review.pdf") as pdf:
        fig = page(
            "Four-axis CHD power routing",
            "Assembly at the recorded focus drawing pose   ·   millimetres   ·   restrained prototype",
        )
        picture(fig, [0.038, 0.245, 0.59, 0.60], DEST / "routed-arm.png")
        fig.text(
            0.642, 0.790, "Assembly datums", fontsize=16, color=TEAL, weight="bold"
        )
        fig.text(
            0.642,
            0.730,
            "Stator clamp clock, J1 through J4\n90°  /  270°  /  0°  /  180°",
            fontsize=12,
            va="top",
            linespacing=1.5,
        )
        fig.text(
            0.642,
            0.608,
            "Grip center spacing   10 mm\nJacket diameter   6.30 mm\nCenterline bend radius   50.4 mm\nEach occupied grip   18 mm",
            fontsize=11,
            va="top",
            linespacing=1.6,
        )
        fig.text(
            0.642, 0.402, "Branch destinations", fontsize=14, color=TEAL, weight="bold"
        )
        for y, color, label in [
            (0.35, "#548528", "Green     J2"),
            (0.30, "#bd5d1b", "Orange   J3"),
            (0.25, "#206daa", "Blue        J4"),
        ]:
            fig.text(0.642, y, label, color=color, weight="bold", fontsize=11)
        fig.text(
            0.055,
            0.159,
            "Cable allocations between grip faces",
            fontsize=15,
            color=TEAL,
            weight="bold",
        )
        fig.text(
            0.055,
            0.110,
            "J1–J2    3 × 610.761 mm                 J2–J3    2 × 610.761 mm                 J3–J4    1 × 361.381 mm",
            fontsize=12,
        )
        fig.text(
            0.055,
            0.063,
            "Six exposed spans belong to three through branches. A fourth branch serves J1 at the base.",
            fontsize=10,
            color=GRAY,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Three-channel bend gauge",
            "Print one reversible piece   ·   verify the finished groove radius and pitch before measuring the arm",
        )
        ax = fig.add_axes([0.07, 0.22, 0.43, 0.59], aspect="equal")
        R = DEFAULT_RADIUS
        t = np.deg2rad(np.linspace(0, 95, 161))

        def yz(r, a):
            return R - r * np.cos(a), r * np.sin(a)

        ax.fill(
            np.r_[yz(R, t)[0], yz(R - 10, t)[0][::-1]],
            np.r_[yz(R, t)[1], yz(R - 10, t)[1][::-1]],
            color="#d4e5e3",
        )
        ax.plot(*yz(R, t), color=TEAL, lw=2)
        for a in [0, *gauge["notches_deg"], 95]:
            th = np.deg2rad(a)
            ax.plot(*np.array([yz(R - 4, th), yz(R + 1, th)]).T, color=INK, linewidth=1)
            x, y = yz(R + 5, th)
            ax.text(x, y, f"{a}°", ha="center", va="center", fontsize=9)
        ax.set(
            xlim=(-11, 63), ylim=(-8, 64), xlabel="Local Y (mm)", ylabel="Local Z (mm)"
        )
        ax.spines[["top", "right"]].set_visible(False)
        ax = fig.add_axes([0.59, 0.54, 0.33, 0.23], aspect="equal")
        ax.plot([-18, 18], [-10, -10], color=TEAL)
        for x in [-18, 18]:
            ax.plot([x, x], [-10, 0], color=TEAL)
        for x in (-10, 0, 10):
            ax.add_patch(
                Arc((x, 0), 6.70, 6.70, theta1=180, theta2=360, color=TEAL, lw=2)
            )
            ax.add_patch(plt.Circle((x, 0), 3.15, fill=False, color="#ae5a24", lw=1))
        for left, right in [(-18, -13.35), (-6.65, -3.35), (3.35, 6.65), (13.35, 18)]:
            ax.plot([left, right], [0, 0], color=TEAL)
        ax.set(xlim=(-20, 20), ylim=(-12, 6))
        ax.axis("off")
        fig.text(
            0.56,
            0.77,
            "Section at the starting face",
            fontsize=13,
            color=TEAL,
            weight="bold",
        )
        fig.text(
            0.56,
            0.49,
            "Three Ø6.70 mm open grooves on 10 mm centers.\nThe nominal jacket has 0.20 mm radial clearance.",
            fontsize=11,
            linespacing=1.5,
        )
        fig.text(
            0.56,
            0.39,
            "Place the cable tangent at the 0° face. Use the\nedge notch for departure or arrival. Reverse the\ngauge for the opposite grip. Dress the J1 exits\nto 80° and the J2 entries to the 95° end face.",
            fontsize=11,
            va="top",
            linespacing=1.5,
        )
        fig.text(
            0.06,
            0.115,
            "Mark both grip faces on the relaxed cable. Measure exposed length along its centerline and check again after motion reversal.",
            fontsize=10,
        )
        fig.text(
            0.06,
            0.069,
            "The tool checks shape during assembly. Install only the qualified clamp and liner on the moving arm.",
            fontsize=10,
            color=GRAY,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Camera support clearance",
            "Same support footprint and model   ·   a clear approach and an obstructed insertion",
        )
        for i, (folder, title) in enumerate(
            [("tall", "Approach at J1 +55.05°"), ("refined", "Insertion at J1 +60.23°")]
        ):
            left = 0.055 + i * 0.46
            picture(
                fig, [left, 0.448, 0.432, 0.385], DEST / folder / "stand-detail.png"
            )
            fig.text(left, 0.411, title, fontsize=13, color=TEAL, weight="bold")
        with (DEST / "stand-height-envelope.csv").open() as f:
            rows = list(csv.DictReader(f))
        ax = fig.add_axes([0.09, 0.105, 0.42, 0.229])
        for tol, label in [(0, "Surveyed nominal"), (2, "±2 mm XY, +1 mm height")]:
            group = [
                r
                for r in rows
                if int(r["xy_each_side_tolerance_mm"]) == tol
                and 270 <= int(r["stand_height_mm"]) <= 286
            ]
            ax.plot(
                [int(r["stand_height_mm"]) for r in group],
                [float(r["minimum_guaranteed_gap_mm"]) for r in group],
                ".-",
                label=label,
            )
        ax.axhline(0, color=GRAY, lw=0.7)
        ax.set(xlabel="Support height (mm)", ylabel="Gap bound (mm)")
        ax.legend(fontsize=7, frameon=False)
        ax.spines[["top", "right"]].set_visible(False)
        fig.text(
            0.57,
            0.315,
            "A 305 mm stand clears the approaching jacket\nby 0.964 mm at the CAD witness. The next\ninsertion intersects it by 134.90 mm³.",
            fontsize=11,
            va="top",
            linespacing=1.5,
        )
        fig.text(
            0.57,
            0.175,
            "The height sweep encloses the three modeled\nJ1 leads at all 84,887 recorded J1 angles.\nMeasure the actual cables and stand on the bench.",
            fontsize=10,
            color=GRAY,
            va="top",
            linespacing=1.5,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    run()
