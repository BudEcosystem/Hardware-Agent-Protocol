"""Draw the verified nominal staging clearances and local service directions."""

import json
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Rectangle

OUT = Path(__file__).parent / "generated/seam-service"


def draw():
    rows = json.loads((OUT / "open-bench.json").read_bytes())["stations"]
    fig, axes = plt.subplots(
        1,
        3,
        figsize=(13.3, 4.8),
        layout="constrained",
        gridspec_kw={"width_ratios": [1, 1, 1.4]},
    )
    for ax, title, r, h in zip(
        axes[:2],
        ("Original cap head", "Service candidate"),
        (5, 6.8),
        (6, 3.3),
        strict=True,
    ):
        ax.add_patch(Rectangle((-13, 34.5), 26, 5, color="#45515a"))
        ax.add_patch(Rectangle((-13, 0), 9.7, 10, color="#99a8af"))
        ax.add_patch(Rectangle((3.3, 0), 9.7, 10, color="#99a8af"))
        ax.add_patch(Rectangle((-3, 10.5), 6, 20, color="#bf8c49"))
        ax.add_patch(Rectangle((-6, 28.9), 12, 1.6, color="#4877a6"))
        ax.add_patch(Rectangle((-r, 30.5), 2 * r, h, alpha=0.8, color="#bd8340"))
        ax.axhline(34.5, ls=":", lw=0.9, color="#cb614d")
        ax.text(
            0,
            37.2,
            "Motor envelope",
            color="white",
            ha="center",
            va="center",
            fontsize=9,
        )
        ax.annotate(
            "2.0 mm overlap" if h == 6 else "0.7 mm gap",
            xy=(r, 30.5 + h),
            xytext=(-12, 42),
            arrowprops={"arrowstyle": "->", "color": "#283a44"},
            fontsize=10,
        )
        ax.text(
            0,
            3.5,
            "Ø6.6 through",
            ha="center",
            fontsize=9,
            bbox=dict(facecolor="white", edgecolor="none", alpha=0.85),
        )
        ax.text(0, -3, "Tip 0.5 mm above input plate", ha="center", fontsize=9)
        ax.set(
            xlim=(-15, 16),
            ylim=(-6, 45),
            title=title,
            ylabel="Height from mating face (mm)",
            xticks=[],
        )
        ax.set_aspect("equal")
        ax.spines[["top", "right", "bottom"]].set_visible(False)
    ax = axes[2]
    ax.add_patch(Circle((0, 0), 76, facecolor="#f2f4f5", edgecolor="#78868f"))
    ax.add_patch(Circle((0, 0), 53, fill=False, ec="#72818b", ls="--"))
    for row in rows:
        a = np.deg2rad(45 + 90 * (row["station"] - 1))
        radial = np.array([np.cos(a), np.sin(a)])
        xy = 40 * radial
        ax.add_patch(Circle(68 * radial, 6, color="#34444e"))
        entry = np.deg2rad(row["entry_deg"])
        start = xy + 90 * np.array([np.cos(entry), np.sin(entry)])
        ax.annotate(
            "",
            xy=xy,
            xytext=start,
            arrowprops=dict(arrowstyle="-|>", color="#2474a6", lw=2),
        )
        ax.add_patch(Circle(xy, 6.8, fill=False, color="#9a5a1a"))
    ax.set(
        aspect="equal",
        title="Bolt entry in receiver coordinates",
        xlim=(-135, 135),
        ylim=(-135, 135),
        xlabel="Local X (mm)",
        ylabel="Local Y (mm)",
    )
    fig.suptitle(
        "TA90-A intermodule service clearance at the two-joint home pose", fontsize=15
    )
    fig.savefig(OUT / "service-clearance.pdf")
    fig.savefig(OUT / "service-clearance.png", dpi=140)
    plt.close(fig)


if __name__ == "__main__":
    draw()
