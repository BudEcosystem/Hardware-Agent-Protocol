"""Draw the projected mechanism geometry and the force / position assumptions used in the study."""

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle
from geometry import (
    DRIVE_R,
    HORN_H,
    P,
    PAD_X,
    PARK_TIP,
    PIVOT,
    PRELOAD_N,
    SENSOR_HEIGHT,
    SENSOR_X,
    SPRING_N_MM,
    TILT,
    TIP_R,
    compression,
    displacement,
    rocker,
    surface,
)


def section(ax, ang, q, title):
    xx, zz = rocker(q).T
    ax.fill_between([-19, 19], -4, 0, color="#c4cac5")
    ax.plot(xx, zz, color="#233d3b", lw=2.5)
    ax.plot(*PIVOT, "o", color="#527074", ms=3)
    for s in (-1, 1):
        x = s * PAD_X
        shift = displacement(ang, s)
        delta = compression(ang, q, s)
        y0 = PARK_TIP + shift + delta
        ax.add_patch(
            Rectangle(
                (x - 2.22, 13.25 + shift),
                4.44,
                26.25,
                fc="#d2bd83",
                ec="#8a764a",
                lw=0.7,
            )
        )
        ax.add_patch(
            Circle((x, y0 + TIP_R), TIP_R, fc="#edebdd", ec="#715f48", lw=0.65)
        )
        ax.plot([x, x], [y0 + TIP_R, 14.8 + shift + delta], lw=1.6, color="#827a61")
        n = np.arange(23)
        h = 16.2 - delta
        ax.plot(
            x + 0.95 * np.where(n % 2, 1, -1),
            14.8 + shift + delta + n * h / 22,
            color="#445956",
            lw=0.6,
        )
        pivotx = s * DRIVE_R * np.cos(np.deg2rad(ang))
        ax.plot([0, pivotx], [HORN_H, HORN_H + shift], color="#214d64", lw=3)
        ax.plot(pivotx, HORN_H + shift, "o", color="#47685a", ms=3)
    ax.plot(
        [-SENSOR_X, SENSOR_X],
        [SENSOR_HEIGHT] * 2,
        "v",
        color="#307767",
        ms=3,
        label="Fixed optical heads",
    )
    ax.set(
        xlim=(-19, 19),
        ylim=(-4, 55),
        aspect="equal",
        title=title,
        xticks=[-12, 0, 12],
        yticks=[0, 10, 20, 30, 42, 50],
    )
    ax.grid(alpha=0.15)
    ax.set_xlabel("Across switch (mm)")


def main():
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9,
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )
    with PdfPages(P / "cad/Lamp-rocker-sections.pdf") as pdf:
        fig, axs = plt.subplots(1, 3, figsize=(11.7, 7.3), layout="constrained")
        fig.suptitle(
            "External lamp rocker   |   left and right guided pressers",
            fontsize=18,
            weight="bold",
        )
        for ax, ang, q, title in zip(
            axs,
            [0, 47, -47],
            [-1, 1, -1],
            ["Released · factory OFF", "Press I · factory ON", "Press O · factory OFF"],
        ):
            section(ax, ang, q, title)
        axs[0].set_ylabel("Outward from factory panel (mm)")
        fig.supxlabel(
            "Projected section through the two noses. The optical heads sit in an adjacent plane. Actual pivot 1.61 mm behind panel.\n"
            "Reflected factory surface at ±16.68° · horn ±47° · eccentric radius 12.0 mm · supply isolated after neutral.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig, axs = plt.subplots(1, 2, figsize=(11.7, 6.2), layout="constrained")
        fig.suptitle(
            "First-article commissioning   |   fixed geometry and assumed spring load",
            fontsize=16,
            weight="bold",
        )
        for q in (-1, 0, 1):
            angles = np.arange(0, 47.1, 1)
            load = np.array([compression(a, q, -1) for a in angles])
            force = np.where(load > 0, PRELOAD_N + SPRING_N_MM * load, 0)
            axs[0].plot(
                angles,
                force,
                label={-1: "Jammed in OFF", 0: "Midpoint", 1: "Already ON"}[q],
                lw=2,
            )
        axs[0].axhline(1.8, color="gray", ls=":", label="Assumed snap resistance")
        axs[0].set(
            xlabel="Horn angle towards I (°)",
            ylabel="Pusher force (N)",
            title="Elastic force at a fixed rocker angle",
        )
        axs[0].legend()
        axs[0].grid(alpha=0.2)
        qs = np.linspace(-1, 1, 75)
        for side, label in ((-1, "I-side sensor"), (1, "O-side sensor")):
            axs[1].plot(
                qs * TILT,
                [SENSOR_HEIGHT - 0.062 - surface(q, side * SENSOR_X) for q in qs],
                lw=2,
                label=label,
            )
        axs[1].axhspan(
            0.2,
            2.5,
            color="#bddec9",
            alpha=0.5,
            label="Vishay >20% relative output band",
        )
        axs[1].set(
            xlabel="Rocker angle (°)",
            ylabel="White strip to sensor face (mm)",
            title="Independent readback after horn withdrawal",
        )
        axs[1].legend()
        axs[1].grid(alpha=0.2)
        fig.supxlabel(
            "Optical return and switch force require local measurement. Curves use nominal dimensions and a mirror-symmetric second detent.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    main()
