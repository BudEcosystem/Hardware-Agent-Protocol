"""Render the recorded stop and transfer results directly from the packet replay."""

import json
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

D = (
    Path(__file__).resolve().parent
    / "generated/post-mount/dynamic-loads/power/brake-faults/sampled-controller"
)
a = json.loads((D / "audit.json").read_text())
fig, axes = plt.subplots(
    1, 2, figsize=(12.5, 5.2), gridspec_kw={"width_ratios": [1, 1.1]}
)
fig.subplots_adjust(left=0.13, right=0.97, bottom=0.20, top=0.76, wspace=0.52)
fig.suptitle(
    "What the 4 ms stop controller could verify",
    fontsize=21,
    x=0.04,
    ha="left",
    y=0.97,
    color="#17383e",
    weight="bold",
)
fig.text(
    0.04,
    0.85,
    "Four-axis pickup arm  •  Single primary brake unavailable  •  Simulated cabinet and load-side sensors",
    color="#456269",
    fontsize=11,
)
for ax in axes:
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#b4c5c4")
    ax.tick_params(axis="both", colors="#355459", length=0, pad=6)
    ax.set_axisbelow(True)
    ax.grid(axis="x", color="#e2e9e8")
axes[0].set_title(
    "16 limiting stops at 180°/s²", loc="left", pad=14, color="#17383e", weight="bold"
)
model = a["ideal_sensor_model"]
ok = [
    16 - model[k]["0.00025"]["exhausted"]
    for k in ("point-sampled", "interval", "interval-reaction")
]
ok.append(
    a["independent_witness"]["preview/nominal"]["0.00025"]["transfers"]["confirmed"]
)
labels = [
    "Prior controller",
    "Interval average",
    "Spring prediction",
    "With sensor proof",
]
y = np.arange(4)
axes[0].barh(y, ok, color=["#a5bcbd", "#739b9f", "#557e83", "#116873"], height=0.59)
for i, n in enumerate(ok):
    axes[0].text(
        n - 0.4, i, str(n), va="center", ha="right", color="white", weight="bold"
    )
axes[0].set_yticks(y, labels)
axes[0].invert_yaxis()
axes[0].set_xlim(0, 16.25)
axes[0].set_xticks([0, 4, 8, 12, 16])
axes[0].set_xlabel("Completed transfers", color="#355459", labelpad=10)
axes[1].set_title(
    "1,232 stops at 160°/s²", loc="left", pad=14, color="#17383e", weight="bold"
)
field = a["field_half_ms"]
ok = np.array([field[str(i)]["transfers"].get("confirmed", 0) for i in range(1, 5)])
axes[1].barh(y, ok, height=0.59, color="#116873", label="Sensor confirmed")
axes[1].barh(y, 308 - ok, left=ok, height=0.59, color="#e8d7c5", label="Refused")
for i, n in enumerate(ok):
    if n:
        axes[1].text(
            n / 2, i, str(n), va="center", ha="center", color="white", weight="bold"
        )
    axes[1].text(
        n + (308 - n) / 2,
        i,
        str(308 - n),
        va="center",
        ha="center",
        color="#543e2c",
        weight="bold",
    )
axes[1].set_yticks(y, [f"J{i}" for i in range(1, 5)])
axes[1].invert_yaxis()
axes[1].set_xlim(0, 308)
axes[1].set_xticks([0, 100, 200, 308])
axes[1].legend(ncol=2, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.1))
fig.text(
    0.04,
    0.035,
    "Left: 0.25 ms mechanics. Right: 0.5 ms mechanics. All 37 changed classifications from the 1 ms sweep were checked again at 0.25 ms.",
    fontsize=9,
    color="#456269",
)
fig.savefig(D / "controller-results.png", dpi=155)
fig.savefig(D / "controller-results.pdf")
