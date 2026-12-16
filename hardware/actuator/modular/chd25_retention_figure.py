"""Render a one-page comparison of mounting sensitivity from the installed six-axis load coefficients."""

import json
import numpy as np
from matplotlib import pyplot as plt
from chd25_mount_tilt import DEFAULT, envelope


def draw(folder):
    data = dict(np.load(folder / "pose-loads.npz", allow_pickle=False))
    angles = np.linspace(0, 90, 181)
    load = np.array([envelope(data, a, 10, 1).max(0) for a in angles])
    crossing = json.loads((folder / "mount-tilt.json").read_bytes())[-1][
        "above_threshold_tilt_deg"
    ]
    fig, ax = plt.subplots(figsize=(10, 6))
    fig.subplots_adjust(left=0.105, bottom=0.22, right=0.84, top=0.83)
    fig.text(0.105, 0.92, "Six-axis holding load versus base tilt", size=20)
    fig.text(
        0.105,
        0.86,
        "4,177 recorded poses   ·   10 N tool force   ·   ±1 N·m spindle torque",
        size=11,
    )
    for axis, color in enumerate(
        ("#397aab", "#913d33", "#347b60", "#715d92", "#a06219", "#546469")
    ):
        ax.plot(angles, load[:, axis], color=color, lw=2, label=f"J{axis+1}")
    ax.axhline(63, ls="--", lw=1, color="#444")
    ax.plot(crossing, 63, "o", color="#913d33")
    ax.annotate(
        f"J2 reaches the 63 N·m drive budget at {crossing:.1f}°",
        (crossing, 63),
        xytext=(6, 77),
        arrowprops=dict(arrowstyle="->", color="#666"),
        fontsize=9,
    )
    ax.set(
        xlim=(0, 90),
        ylim=(0, 85),
        xticks=np.arange(0, 91, 15),
        xlabel="Maximum tilt from upright, any azimuth (degrees)",
        ylabel="Peak static output torque (N·m)",
    )
    ax.grid(alpha=0.18)
    ax.legend(frameon=False, loc="center left", bbox_to_anchor=(1.02, 0.5))
    fig.text(
        0.105,
        0.065,
        "Each curve maximizes one joint over the sampled poses and admissible load directions.\nMotion after power loss, brake response and the strength of a wall installation require separate tests.",
        size=9,
    )
    fig.savefig(folder / "mount-tilt.pdf")
    plt.close(fig)


if __name__ == "__main__":
    draw(DEFAULT)
