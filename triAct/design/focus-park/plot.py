"""Dimensioned switch-window review from the saved-mesh verification, in mm."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
d = json.loads((HERE / "review/fit.json").read_text())
x, y = np.asarray(d["traces_mm"]).T
fig, (a, b) = plt.subplots(
    2, 1, figsize=(9.0, 5.8), height_ratios=[1.5, 1], layout="constrained"
)
fig.suptitle(
    "Independent focus park contact", ha="left", x=0.065, fontsize=17, fontweight="bold"
)
for ax in (a, b):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="x", color="#dddddd", lw=0.6, zorder=0)
a.plot(x, y - 7.05, color="#1e655a", lw=2.3, label="Nominal plunger displacement")
a.axhline(0.45, color="#5b6263", ls="--", lw=1.0, label="Nominal operating point")
a.axhline(
    0.33, color="#b05734", ls=":", lw=1.2, label="Release at maximum differential"
)
a.set(
    xlim=(-6.5, 2.5),
    ylim=(-0.025, 0.64),
    ylabel="Plunger movement (mm)",
    xlabel="Stage offset (mm)",
)
a.legend(loc="upper right", frameon=False, fontsize=8)
a.set_title("Full examined stroke", loc="left", fontsize=11)
for i, (key, title, c) in enumerate(
    [
        ("guaranteed_assertion_interval_mm", "Always asserted", "#19705d"),
        ("any_possible_assertion_envelope_mm", "May be asserted", "#b76b26"),
        ("original_park_band_mm", "Studied park band", "#617072"),
    ]
):
    lower, upper = d[key]
    b.plot([lower, upper], [i, i], color=c, lw=7, solid_capstyle="butt", zorder=2)
    b.text(lower, i + 0.15, f"{lower:.3f}", ha="center", fontsize=8)
    b.text(upper, i + 0.15, f"{upper:.3f}", ha="center", fontsize=8)
b.axvline(-3.0, color="#5d6465", ls="--", lw=0.85)
b.set(
    ylim=(-0.35, 2.48),
    xlim=(-4.1, -1.6),
    yticks=[0, 1, 2],
    yticklabels=["Always asserted", "May be asserted", "Studied park band"],
    xlabel="Stage offset (mm)",
)
b.set_title(
    "Stationary stage after the specified mechanical adjustments",
    loc="left",
    fontsize=11,
)
fig.savefig(HERE / "review/park-window.pdf")
