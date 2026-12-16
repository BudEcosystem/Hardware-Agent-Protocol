"""Plot the measured stop trade-off for the first-article review."""

import json
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def draw(folder):
    report = json.loads((folder / "acceptance.json").read_text())
    c = report["comparison"]
    fig, (a, b) = plt.subplots(1, 2, figsize=(10.4, 4.6), layout="constrained")
    for speed in (48, 120, 180, 240):
        r = c[f"controlled-{speed}"]
        x, y = r["peak_tool_excursion_mm"], r["peak_loaded_drive_bound_nm"]
        a.plot(x, y, "o", color="#086c63")
        a.annotate(f"{speed}°/s²", (x, y), xytext=(5, 3), textcoords="offset points")
    a.axhline(28, color="#9e4e2f", ls="--")
    a.text(38, 28.5, "28 N·m drive limit", ha="right", color="#854123")
    a.set(
        xlabel="Peak excursion at payload datum (mm)",
        ylabel="Peak loaded motor demand bound (N·m)",
        xlim=(4, 48),
        title="Controlled-stop candidates",
    )
    profiles = ["nominal", "controlled-180", "power-loss"]
    labels = ["Operating", "Controlled\n180°/s²", "Power loss"]
    for k, (metric, label, color) in enumerate(
        (
            ("separation_n", "Separation", "#156a65"),
            ("compression_n", "Compression", "#91aba3"),
            ("shear_bound_n", "Shear bound", "#a46240"),
        )
    ):
        b.bar(
            [i + (k - 1) * 0.24 for i in range(3)],
            [c[p]["worst"]["rear"][metric]["value"] for p in profiles],
            width=0.23,
            label=label,
            color=color,
        )
    b.set(
        xticks=range(3),
        xticklabels=labels,
        ylabel="Rear-post demand (N)",
        title="Peak individual post load",
    )
    b.legend(frameon=False, fontsize=8, ncol=3, loc="upper left")
    b.set_ylim(0, 1120)
    for ax in (a, b):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.16)
        ax.set_axisbelow(True)
    fig.savefig(folder / "stop-loads.pdf")
    plt.close(fig)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    draw(p.parse_args().folder)
