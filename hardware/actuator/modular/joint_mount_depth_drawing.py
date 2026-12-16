"""Plot the preassembly datum, comparator geometry and blind depth benchmark."""

import argparse
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from assembly_scan.scan_motion.positioner import read


def draw(out):
    fig, (ax, plot) = plt.subplots(
        1,
        2,
        figsize=(11.7, 8.3),
        gridspec_kw={"width_ratios": [1.1, 1]},
        layout="constrained",
    )

    def block(x, y, w, h, color):
        ax.add_patch(
            Rectangle((x, y), w, h, facecolor=color, edgecolor="#273f4a", lw=0.8)
        )

    metal = "#90b1b9"
    steel = "#b4bec7"
    stem = "#ddbe82"
    point = "#c97752"
    for sign in (-1, 1):

        def bar(inner, outer, z, h, c):
            block(inner if sign == 1 else -outer, z, outer - inner, h, c)

        bar(2.5, 9, -10, 10, metal)
        bar(1.4, 6.5, 0, 2.5, steel)
        bar(1.4, 2.3, -0.5, 0.5, steel)
        bar(4.025, 6.5, 2.5, 18, steel)
        bar(1.35, 4, 2.5, 18, stem)
        bar(1.35, 6, 20.5, 2, stem)
    block(-2.45, -9.2, 4.9, 7.7, metal)
    block(-2.25, -10, 4.5, 0.8, metal)
    block(-1.25, -1.5, 2.5, 27, point)
    ax.axhline(0, color="#27686f", ls="--", lw=0.7)
    ax.set_aspect("equal")
    ax.set(
        xlim=(-12, 30),
        ylim=(-12, 28),
        title="Section through one upper post",
        ylabel="Height above motor face (mm)",
        xlabel="Distance from post axis (mm)",
    )
    for note, pt, txt in [
        ("8 mm stem envelope", (3, 15), (11, 20)),
        ("13 mm landing", (6.25, 1), (11, 7)),
        ("1.5 mm nominal recess", (0, -1.5), (11, -3)),
        ("Simplified M6 thread", (2.45, -6), (9, -9)),
    ]:
        ax.annotate(
            note, pt, txt, arrowprops={"arrowstyle": "-", "lw": 0.8}, fontsize=8
        )
    nominal = read(out / "nominal-evaluation.json")["post_intervals_mm"]
    short = read(out / "short-evaluation.json")["post_intervals_mm"]
    names = list(nominal)
    for i, n in enumerate(names):
        plot.plot(
            nominal[n],
            [i + 0.12] * 2,
            c="#177d85",
            lw=3,
            label="Nominal" if i == 0 else None,
        )
        plot.plot(
            short[n],
            [i - 0.12] * 2,
            c="#cb6838",
            lw=3,
            label="Short-post specimen" if i == 0 else None,
        )
    plot.axvspan(
        1.3, 1.7, color="#73a783", alpha=0.22, label="Proposed dimensional window"
    )
    plot.set(
        xlim=(1, 7.3),
        yticks=range(len(names)),
        yticklabels=names,
        xlabel="Calibrated recess interval (mm)",
        title="Two seatings at each of 16 posts",
    )
    plot.invert_yaxis()
    plot.legend(loc="lower right", fontsize=8)
    fig.suptitle("TA90-A pre-motor post inspection", fontsize=18)
    fig.savefig(out / "post-depth-inspection.pdf")
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    draw(p.parse_args().folder)
