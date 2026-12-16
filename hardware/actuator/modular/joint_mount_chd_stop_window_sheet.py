"""Draw the microscope socket replay and independent host timing measurements."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

D = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/simulation/13000/engaged-stops"
)
INK, GREEN, RED = "#19343c", "#217b74", "#b1533a"


def read(file):
    return json.loads((D / file).read_bytes())


def run():
    figure = plt.figure(figsize=(11.7, 8.3))
    figure.text(
        0.075,
        0.918,
        "When a relay keeps sending an old velocity",
        size=23,
        color=INK,
        weight="bold",
    )
    figure.text(
        0.075,
        0.868,
        "CHD-20-100    /    Four-axis microscope pickup    /    Powered stops    /    4 ms drive updates",
        size=11,
        color=GREEN,
    )
    a = figure.add_axes([0.10, 0.46, 0.36, 0.28])
    for name, label, color in (
        ("relay-receive-timer", "Transport timer", RED),
        ("relay-origin-timer", "Source timer", GREEN),
    ):
        s = read(name + "/result.json")["integration"]["result"]
        a.plot(
            np.array(s["time_s"]) * 1000,
            s["axial_margin_mm"],
            color=color,
            lw=2.6,
            label=label,
        )
        if s["phase_failure"]:
            fail = s["phase_failure"]
            a.scatter(
                fail["time_s"] * 1000, fail["axial_margin_mm"], color=color, zorder=4
            )
    a.axhline(0, color=INK, lw=0.8)
    a.set(
        xlabel="Time after the HMS interruption (ms)",
        ylabel="Socket-floor clearance (mm)",
        xlim=(0, 525),
    )
    a.set_title(
        "Two live HMS interruptions", loc="left", weight="bold", color=INK, size=13
    )
    a.legend(loc="lower left", frameon=False, fontsize=9)
    b = figure.add_axes([0.665, 0.46, 0.28, 0.28])
    rows = read("host-receiver.json")["runs"]
    groups = [
        ("sender silent", "Sender silent"),
        ("relay repeats source", "Relay active"),
        ("future source", "Future timestamp"),
        ("mismatched session", "Wrong session"),
        ("receiver suspended", "Receiver suspended"),
    ]
    for y, (name, label) in enumerate(groups):
        times = [r["elapsed_ms"] for r in rows if r["case"] == name]
        b.scatter(
            times,
            np.linspace(y - 0.12, y + 0.12, len(times)),
            s=16,
            c=RED if y == 4 else GREEN,
        )
    b.axvspan(284, 296, color=RED, alpha=0.16)
    b.set(
        yticks=range(len(groups)),
        yticklabels=[label for _, label in groups],
        xlabel="Time to host stop request (ms)",
        xlim=(0, 350),
    )
    b.set_title(
        "Compiled receiver on Linux", loc="left", weight="bold", color=INK, size=13
    )
    for ax in (a, b):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="x", alpha=0.15)
    figure.text(
        0.075,
        0.315,
        "Where the simulated pickup runs out of room",
        size=14,
        weight="bold",
        color=INK,
    )
    figure.text(
        0.075,
        0.26,
        "At the selected insertion triggers, a powered stop begun at 284 ms held at stage X, stage Y and light.\nBeginning at 288 ms crossed the modeled floor limit. The corresponding focus delays were 292 and 296 ms.",
        size=11,
        linespacing=1.5,
    )
    figure.text(
        0.075,
        0.145,
        "The shaded band marks those modeled command-delay boundaries. Host points are individual trials measured on\na shared monotonic clock. Actual drive timing, output retention and installed end float still need bench measurements.",
        size=10,
        color=INK,
        linespacing=1.5,
    )
    figure.savefig(D / "relay-stop-review.pdf")
    plt.close(figure)


if __name__ == "__main__":
    run()
