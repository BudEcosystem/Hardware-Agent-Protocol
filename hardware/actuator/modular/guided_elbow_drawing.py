"""Draw native STEP sections of the serviceable elbow and the registration of its grips."""

import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from camera_wrist_drawing import section
from guided_elbow import DEST, EARS


def main():
    body, saddle, cover = [
        cq.importers.importStep(str(DEST / (k + ".step"))).val()
        for k in ("body", "saddle", "cover")
    ]
    fig, axes = plt.subplots(
        1,
        2,
        figsize=(12, 6.8),
        gridspec_kw={"width_ratios": [1.25, 1]},
    )
    fig.subplots_adjust(top=0.83, bottom=0.17, wspace=0.30)
    fig.suptitle("TA90-A  |  R45 camera-cable guide", fontsize=17)
    ax = axes[0]
    plane = cq.Face.makePlane(250, 250, (0, 0, 40), (0, 1, 0))
    section(ax, body, plane, (0, 2), "#455862")
    theta = np.linspace(0, np.pi / 2, 100)
    ax.plot(
        np.r_[0, 0, 45 * (1 - np.cos(theta)), 76],
        np.r_[0, 31, 31 + 45 * np.sin(theta), 76],
        color="#207c94",
        lw=2,
        label="Camera centerline",
    )
    ax.plot([0, 0], [20, 28], color="#c97513", lw=6, label="8 mm jacket grips")
    ax.plot([48, 56], [76, 76], color="#c97513", lw=6)
    for x, z in EARS:
        ax.plot(x, z, "+", color="#951557", markersize=8)
    ax.annotate(
        "R45", xy=(13.2, 62.8), xytext=(34, 35), arrowprops={"arrowstyle": "->"}
    )
    ax.set(
        title="Center plane and projected cover screw centers",
        xlabel="X (mm)",
        ylabel="Z (mm)",
    )
    ax.legend(loc="upper left", fontsize=8)
    ax = axes[1]
    plane = cq.Face.makePlane(200, 200, (0, 0, 25), (0, 0, 1))
    for item, c in [(body, "#455862"), (saddle, "#207c94"), (cover, "#a56623")]:
        section(ax, item, plane, (0, 1), c)
    for r, c in [(5.75, "#517348"), (3.75, "#207c94")]:
        ax.add_patch(plt.Circle((0, 0), r, fill=False, color=c, lw=1.6))
    ax.plot([-3, 3], [0, 0], ls=":", color="black")
    ax.annotate(
        "Lift cover along +Y",
        xy=(3, 29),
        xytext=(3, 23),
        ha="center",
        arrowprops={"arrowstyle": "->"},
    )
    ax.set(
        title="Grip section at Z = 25 mm",
        xlabel="X (mm)",
        ylabel="Y (mm)",
        ylim=(-25, 33),
        xlim=(-28, 28),
    )
    fig.supxlabel(
        "Input datum Z = 0. Output datum X = 76, Z = 76. Nominal installed cable Ø7.5. Bodies shown at zero jacket preload.",
        fontsize=9,
    )
    for ax in axes:
        ax.grid(alpha=0.16)
    fig.savefig(DEST / "installation.pdf")
    plt.close(fig)


if __name__ == "__main__":
    main()
