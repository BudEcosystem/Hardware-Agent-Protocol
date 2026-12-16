"""Draw the mount loads, powered-stop tradeoff and live clamp-interlock observations."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

FOLDER = Path(__file__).resolve().parent / "generated/post-mount/chd-20/foundation"
INK = "#183b43"
TEAL = "#317b79"
GOLD = "#ab7336"


def run():
    grip = json.loads((FOLDER / "dynamic-grip.json").read_bytes())["summary"]
    rates = json.loads((FOLDER / "stop-rate-comparison.json").read_bytes())["rows"]
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(
        0.07,
        0.92,
        "What braking adds to the bench load",
        fontsize=24,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.07,
        0.878,
        "CHD-20 pickup   /   40 microscope moves   /   252 powered-stop scenarios   /   0–80 ms command delay",
        fontsize=11,
        color=TEAL,
    )
    a = fig.add_axes([0.10, 0.465, 0.34, 0.30])
    x = np.arange(3)
    for i, (name, color, title) in enumerate(
        [
            ("recorded motion", TEAL, "Inspection"),
            ("powered stop", GOLD, "Powered stop"),
        ]
    ):
        y = [
            grip[name]["groups"][k]["shear"]["upper_n"]
            for k in ("root-seam", "foot-anchors", "frame-bolts")
        ]
        bars = a.bar(x + (i - 0.5) * 0.34, y, 0.32, color=color, label=title)
        a.bar_label(bars, fmt="%.1f", fontsize=9, padding=2)
    a.set_xticks(x, ["Root seam", "Foot anchors", "Frame bolts"])
    a.set_ylabel("Equivalent shear per position (N)")
    a.set_ylim(0, 145)
    a.set_title("All-direction 10 N tool load", loc="left", weight="bold", color=INK)
    a.legend(loc="upper right", frameon=False, fontsize=9)
    b = fig.add_axes([0.60, 0.465, 0.33, 0.30])
    px = [r["max_travel_mm"] for r in rates]
    py = [r["whole_campaign_preload_bounds_n"][1] for r in rates]
    b.plot(px, py, color=TEAL, marker="o", lw=2)
    for k, r in enumerate(rates):
        b.annotate(
            f"{r['free_transfer_rate_deg_s2']}°/s²",
            (px[k], py[k]),
            xytext=(5, 5),
            textcoords="offset points",
            fontsize=9,
        )
    b.set(
        xlabel="Largest free-transfer tool excursion (mm)",
        ylabel="Frame preload bound (N per position)",
        xlim=(24, 47),
        ylim=(356, 450),
    )
    b.set_title(
        "48 matched free-transfer stops per rate",
        loc="left",
        weight="bold",
        color=INK,
        fontsize=11,
    )
    for ax in (a, b):
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=0.2)
        ax.spines[["right", "top"]].set_visible(False)
    fig.text(
        0.07,
        0.32,
        "The load and travel tradeoff",
        fontsize=13,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.07,
        0.283,
        "Reducing free-transfer deceleration from 180 to 90°/s² lowers the modeled frame clamp requirement from 433 to 384 N per\nposition at assumed friction 0.20. The maximum additional tool travel rises from 25.5 to 34.2 mm. Engaged stops retain 180°/s².",
        fontsize=10,
        va="top",
        linespacing=1.45,
    )
    fig.text(0.07, 0.19, "HMS frame witness", fontsize=13, weight="bold", color=INK)
    fig.text(
        0.07,
        0.153,
        "A healthy simulated gauge set cleared the transfer to the light station. Reducing one frame bolt’s retained preload to 390 N\ncaused refusal both at entry and after trajectory preflight. Both refused operations left the reported joint positions unchanged.",
        fontsize=10,
        va="top",
        linespacing=1.45,
    )
    fig.text(
        0.07,
        0.049,
        "Engineering simulation. Installed preload, joint friction, bearing stiffness, stop latency and physical braking remain bench measurements.",
        fontsize=9,
        color=TEAL,
    )
    fig.savefig(FOLDER / "dynamic-mount-review.pdf")
    plt.close(fig)


if __name__ == "__main__":
    run()
