"""Plot spindle uncertainty and the independent load witness from the archived raw-data reductions."""

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from inertia_fit import OUT, estimate


def main():
    bench = json.loads((OUT / "benchmark.json").read_text())["specimens"]
    rows = [r for r in bench if "rotor_kgm2" in r["result"]]
    adversary = estimate(
        OUT / "samples/CONTROL-load-gain.csv.gz",
        json.loads((OUT / "calibration.json").read_text()),
    )
    force = json.loads((OUT / "force-witness.json").read_text())["specimens"]
    challenge = next(r for r in force if r["serial"] == "CONTROL-load-gain")
    fig, (ax, bx) = plt.subplots(
        1, 2, figsize=(11.7, 5), gridspec_kw={"width_ratios": [1.1, 1]}
    )
    fig.subplots_adjust(left=0.13, right=0.97, bottom=0.21, top=0.81, wspace=0.36)
    fig.suptitle(
        "TA90 spindle qualification on synthetic measurements",
        fontsize=17,
        fontweight="bold",
        y=0.95,
    )
    blue, orange, ink = "#116577", "#b35621", "#27333a"
    for a in (ax, bx):
        a.set_axisbelow(True)
        a.grid(axis="x", color="#dae1e3", lw=0.6)
        a.spines[["right", "top"]].set_visible(False)
        a.set_xlabel("Output-side inertia (kg·m²)")
    ax.axvspan(0.981, 1.199, color="#d9eee6")
    labels = []
    for i, row in enumerate(rows):
        f = row["result"]
        lo, hi = f["interval_kgm2"]
        ax.plot([lo, hi], [i, i], lw=3, color=blue)
        ax.plot(f["rotor_kgm2"], i, "o", color=blue, ms=5)
        ax.plot(row["planted_kgm2"], i, "|", color=ink, ms=12, mew=1.3)
        labels.append(row["serial"].replace("CONTROL-", "Control "))
    ax.set_yticks(range(len(rows)), labels)
    ax.invert_yaxis()
    ax.set_title("Six installed joints and three controls", fontsize=12, loc="left")
    ax.legend(
        handles=[
            Line2D([0], [0], color=blue, marker="o", label="Estimate and interval"),
            Line2D([0], [0], color=ink, marker="|", ls="", label="Hidden plant value"),
        ],
        loc="upper left",
        bbox_to_anchor=(-0.17, -0.18),
        frameon=False,
        ncol=2,
        fontsize=8.5,
    )
    bx.axvspan(0.981, 1.199, color="#d9eee6")
    bx.axvline(1.28, ls="--", color=ink, lw=1.2)
    bx.set_title("Load-dependent current gain fault", fontsize=12, loc="left")
    intervals = [adversary["interval_kgm2"]] + challenge["external_kgm2"]
    ylabels = ["Inertia only"] + [
        f"{r} mm, {a:g}°" for r in (90, 205, 305) for a in (1, 1.4)
    ]
    for i, (lo, hi) in enumerate(intervals):
        bx.plot([lo, hi], [i, i], color=orange if i else blue, lw=3)
    bx.set_yticks(range(len(intervals)), ylabels)
    bx.invert_yaxis()
    bx.text(
        0.0,
        -0.24,
        "Green band is the optical study range.\nDashed line marks the hidden 1.28 kg·m² inertia.",
        transform=bx.transAxes,
        fontsize=9,
    )
    fig.savefig(OUT / "inertia-qualification.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    main()
