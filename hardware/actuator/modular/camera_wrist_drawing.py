"""Make a dimensioned installation section from the released camera-wrist STEP."""

import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from pathlib import Path

DEST = Path(__file__).resolve().parent / "generated/camera-wrist"


def section(ax, shape, plane, axes, color):
    cut = shape.intersect(plane)
    for e in cut.Edges():
        pts, _ = e.sample(2 if e.geomType() == "LINE" else 60)
        if len(pts) >= 2:
            ax.plot(
                [p.toTuple()[axes[0]] for p in pts],
                [p.toTuple()[axes[1]] for p in pts],
                color=color,
                linewidth=0.85,
            )
    ax.set_aspect("equal")


def main():
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans"})
    fig = plt.figure(figsize=(10.5, 8), layout="constrained")
    grid = fig.add_gridspec(2, 2, width_ratios=[1, 1.35], height_ratios=[1, 1])
    ax = fig.add_subplot(grid[:, 0])
    arr = cq.importers.importStep(str(DEST / "camera-wrist.step")).val()
    plane = cq.Face.makePlane(1500, 1500, (0, 0, 210), (0, 1, 0))
    section(ax, arr, plane, (0, 2), "#2b3942")
    ax.add_patch(Rectangle((-3.75, -36), 7.5, 492, facecolor="#16759b", alpha=0.5))
    for z, label in (
        (0, "Base datum"),
        (160, "Joint output"),
        (290, "Link seam"),
        (420, "Tool datum"),
    ):
        ax.axhline(z, ls=":", lw=0.7, color="#75838a")
        ax.text(
            -89,
            z + 2,
            label,
            ha="left",
            va="bottom",
            fontsize=8,
            backgroundcolor="white",
        )
    ax.annotate(
        "", (52, 400), (52, 20), arrowprops=dict(arrowstyle="<->", color="#16759b")
    )
    ax.text(
        55,
        210,
        "380 mm credited for twist",
        rotation=90,
        ha="left",
        va="center",
        color="#165a74",
    )
    ax.set(
        xlim=(-92, 94),
        ylim=(-45, 467),
        xlabel="X (mm)",
        ylabel="Z from base input (mm)",
        title="Axial section through the cable",
    )
    cross = fig.add_subplot(grid[0, 1])
    for name, color in (
        ("saddle", "#344a51"),
        ("cap", "#344a51"),
        ("liner-saddle", "#158373"),
        ("liner-cap", "#158373"),
    ):
        solid = cq.importers.importStep(str(DEST / (name + ".step"))).val()
        section(
            cross,
            solid,
            cq.Face.makePlane(100, 100, (0, 0, 0), (0, 0, 1)),
            (0, 1),
            color,
        )
    cross.add_patch(plt.Circle((0, 0), 3.75, color="#16759b", alpha=0.45))
    cross.set(
        xlim=(-20, 20),
        ylim=(-13, 13),
        title="Split clamp at the screw centerline",
        xlabel="X (mm)",
        ylabel="Y (mm)",
    )
    ax = fig.add_subplot(grid[1, 1])
    ax.axis("off")
    ax.text(0, 1, "Installation dimensions", fontsize=14, va="top", weight="bold")
    ax.text(
        0,
        0.86,
        "All dimensions in mm. Neutral assembly shown.\n\n"
        "Joint 160  ·  straight links 2 × 130  ·  face span 420\n"
        "Grip outer faces at Z −26 and +446\n"
        "Through bore Ø18  ·  cable jacket Ø7.5 maximum\n"
        "Free-length allowance excludes 20 at each module end\n\n"
        "Clamp 36 × 22 × 16  ·  unloaded split 1\n"
        "Liner Ø11.5 exterior  ·  Ø7.5 nominal interior\n"
        "Closure screws M3 × 18, X ±13\n"
        "Saddle mounting screws M3 × 22, X ±9, Y −9\n\n"
        "Base anchors 4 × M6 on Ø116, axes at 0/90/180/270°\n"
        "Terminal accessory 4 × M4 on Ø54, same clocking\n"
        "Cable is threaded before connector termination.\n"
        "Size the liner to the measured jacket and validate grip.",
        ha="left",
        va="top",
        linespacing=1.3,
    )
    fig.suptitle("TA90-A  /  Through-cabled camera wrist", fontsize=17, weight="bold")
    fig.savefig(DEST / "installation-section.pdf")
    fig.savefig(DEST / "installation-section.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    main()
