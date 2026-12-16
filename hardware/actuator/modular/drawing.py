"""Produce the first-article interface inspection sheet in mm."""

import math

import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle

from kit import BOLT_R, FACE_R, FACE_T, KEY_R, PILOT_H, PILOT_R, ROOT, THROAT_R


def face(ax, output):
    ink = "#15383b"
    ax.set(aspect="equal", xlim=(-57, 57), ylim=(-58, 59))
    ax.axis("off")
    ax.add_patch(Circle((0, 0), FACE_R, fc="#e6eeee", ec=ink, lw=1.5))
    for r in (PILOT_R, THROAT_R):
        ax.add_patch(Circle((0, 0), r, fc="white" if r == THROAT_R else "none", ec=ink))
    for angle in range(45, 360, 90):
        a = math.radians(angle)
        ax.add_patch(
            Circle((BOLT_R * math.cos(a), BOLT_R * math.sin(a)), 2.5 if output else 3.3, fc="white", ec=ink)
        )
    for angle in [0] if output else range(0, 360, 90):
        a = math.radians(angle)
        ax.add_patch(
            Circle((KEY_R * math.cos(a), KEY_R * math.sin(a)), 2, fc="#a76325" if output else "white", ec=ink)
        )
    ax.add_patch(Circle((0, 0), BOLT_R, fill=False, ls="--", ec="#86a2a2", lw=0.7))
    ax.axhline(0, color="#829595", lw=0.5, ls="-.")
    ax.axvline(0, color="#829595", lw=0.5, ls="-.")
    ax.set_title("Output face" if output else "Input face", loc="left", size=13, color=ink)


def main():
    fig = plt.figure(figsize=(11.7, 8.3), facecolor="white")
    fig.text(0.06, 0.92, "TriAct module interface", fontsize=23, color="#15383b", weight="bold")
    fig.text(
        0.06,
        0.875,
        "First-article inspection drawing     /     TA90-A     /     mm     /     nominal views",
        fontsize=11,
    )
    face(fig.add_axes([0.05, 0.40, 0.29, 0.42]), False)
    face(fig.add_axes([0.355, 0.40, 0.29, 0.42]), True)
    ax = fig.add_axes([0.70, 0.46, 0.26, 0.32], aspect="equal", xlim=(-16, 18), ylim=(5, 50))
    ax.axis("off")
    ax.set_title("Mated section", loc="left", size=13, color="#15383b")
    ax.add_patch(Rectangle((-FACE_T, THROAT_R), FACE_T, FACE_R - THROAT_R, fc="#9ab4b4", ec="#15383b"))
    ax.add_patch(Rectangle((0, THROAT_R), FACE_T, FACE_R - THROAT_R, fc="#e6eeee", ec="#15383b"))
    ax.add_patch(Rectangle((0, THROAT_R), PILOT_H + 0.25, PILOT_R + 0.04 - THROAT_R, fc="white", ec="none"))
    ax.add_patch(Rectangle((0, THROAT_R), PILOT_H, PILOT_R - THROAT_R, fc="#9ab4b4", ec="#15383b"))
    ax.plot([0, 0], [PILOT_R, FACE_R + 2], color="#15383b", lw=1)
    ax.text(-14, 6, "OUT", fontsize=9)
    ax.text(3, 6, "IN", fontsize=9)
    sections = [
        (
            0.06,
            "Center and register",
            [
                "Ø96 face envelope, Ø18 central passage.",
                "Output pilot Ø48.00 × 2.00 projection.",
                "Input recess Ø48.08 × 2.25 deep.",
                "Seat and inspect the annular mating lands.",
            ],
        ),
        (
            0.365,
            "Clamp and clock",
            [
                "4 × M6 on Ø80 PCD at 45°, 135°, 225°, 315°.",
                "Input Ø6.6 through, output M6 × 1 tapped.",
                "Output key center at X+34, Y0.",
                "Input pockets Ø4.02 × 4.50 at 90° intervals.",
            ],
        ),
        (
            0.685,
            "Replaceable locator",
            [
                "Steel Ø4 stem, 7.00 engagement.",
                "Head Ø3.98 with radial flats 3.40 apart.",
                "Projection 3.50. Align flats radially.",
                "Select retention fit after finish inspection.",
            ],
        ),
    ]
    for x, title, lines in sections:
        fig.text(x, 0.33, title, fontsize=12, color="#15383b", weight="bold")
        for j, line in enumerate(lines):
            fig.text(x, 0.288 - 0.037 * j, line, fontsize=9.4)
    fig.text(
        0.06,
        0.075,
        "Machine the register, key location and clamp pattern from a common datum. Measure coaxiality, face runout and repeatability after reclocking.",
        fontsize=9,
    )
    fig.text(
        0.06,
        0.039,
        "The STEP assemblies carry module-specific geometry. Supplier interface confirmation, joint preload, tolerance release and loaded qualification are open.",
        fontsize=8,
        color="#526166",
    )
    with PdfPages(ROOT / "generated/interface-inspection.pdf") as pdf:
        pdf.savefig(fig)
    plt.close(fig)


if __name__ == "__main__":
    main()
