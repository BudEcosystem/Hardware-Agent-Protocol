"""Plot the encoder-time clearance and wrist overtravel from the CHD stop trials."""

import json
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

FOLDER = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/simulation/13000/engaged-stops"
)


def read(path):
    return json.loads(path.read_bytes())


def draw():
    colors = ["#1c726c", "#af4738", "#355b8b"]
    fig, (ax, bx) = plt.subplots(
        1, 2, figsize=(11.7, 6.2), gridspec_kw={"width_ratios": [1.25, 1]}
    )
    fig.subplots_adjust(left=0.078, right=0.97, top=0.75, bottom=0.21, wspace=0.29)
    fig.text(
        0.078,
        0.93,
        "Stopping the CHD arm during knob engagement",
        fontsize=20,
        weight="bold",
        color="#203c42",
    )
    fig.text(
        0.078,
        0.865,
        "Simulated 48 V joint  •  4 ms controller  •  13,000 N·m/rad assumed gear stiffness",
        fontsize=12,
        color="#4b6167",
    )
    for case, label, c in zip(
        ("nominal", "stale-command", "command-expiry"),
        ("20 ms remote stop", "600 ms remote stop", "20 ms local expiry"),
        colors,
    ):
        r = read(FOLDER / case / "result.json")["integration"]["result"]
        t = np.array(r["time_s"]) * 1000
        ax.plot(
            t,
            r["axial_margin_mm"],
            color=c,
            linestyle="--" if case == "command-expiry" else "-",
            linewidth=2.1,
            label=label,
        )
        if f := r["phase_failure"]:
            ax.scatter(
                1000 * f["time_s"],
                f["axial_margin_mm"],
                c=c,
                marker="x",
                s=75,
                zorder=3,
            )
        else:
            ax.scatter(t[-1], r["axial_margin_mm"][-1], c=c, s=20)
    ax.axhline(0, linewidth=0.8, c="#444444")
    ax.set(
        xlabel="Time from HMS interruption (ms)",
        ylabel="Socket floor clearance (mm)",
        title="Focus insertion at 55–56% of the stroke",
    )
    ax.legend(loc="lower left", bbox_to_anchor=(0.0, 0.06), fontsize=9, frameon=False)
    rows = read(FOLDER / "cases.json")["records"]
    for rate, c in zip((60, 120, 180), colors):
        delays = (0, 20, 80)
        travel = []
        for delay in delays:
            travel.append(
                max(
                    abs(r["wrist_travel_deg"])
                    for r in rows
                    if r["phase"].startswith("turn ")
                    and r["delay_ms"] == delay
                    and r["rate_deg_s2"] == rate
                    and r["model"] == "uncompensated-output"
                )
            )
        bx.plot(delays, travel, "o-", color=c, label=f"{rate}°/s²", linewidth=2.1, ms=5)
    bx.set(
        xlabel="Delay before deceleration (ms)",
        ylabel="Largest wrist overtravel (°)",
        title="23 dial turns at nine trigger points",
        xticks=[0, 20, 40, 60, 80],
        ylim=(0, 3.35),
    )
    bx.legend(frameon=False, fontsize=10)
    for a in (ax, bx):
        a.spines[["right", "top"]].set_visible(False)
        a.grid(axis="y", color="#dfe7e7", linewidth=0.7)
        a.set_axisbelow(True)
        a.title.set_fontsize(12)
    fig.text(
        0.078,
        0.08,
        "The cross marks the first predicted floor contact. Manufacturing STEP solids intersect at that pose with adverse shaft end float.",
        fontsize=10,
        color="#44585e",
    )
    fig.text(
        0.078,
        0.045,
        "Powered hold uses simulated encoder feedback. Hardware watchdog, command timing, brake and impact response require a physical test.",
        fontsize=10,
        color="#44585e",
    )
    fig.savefig(FOLDER / "stop-review.pdf")
    plt.close(fig)


if __name__ == "__main__":
    draw()
