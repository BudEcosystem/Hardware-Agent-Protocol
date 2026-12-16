"""Show the recorded camera shutters and the independent dial and image measurements."""

import json
import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from joint_mount_chd_field_motion_benchmark import OUT
from joint_mount_chd_roboflex_trial import CASE


def plot():
    folder = OUT / "dual-reference/excursion" / CASE
    d = json.loads((folder / "field-motion.json").read_bytes())
    row = d["bursts"][0]["samples"]
    shots = [
        cv2.imread(str(folder / "frames" / (r["frame"] + ".png")), cv2.IMREAD_UNCHANGED)
        for r in row
    ]
    fig = plt.figure(figsize=(9, 6.5), layout="constrained")
    grid = fig.add_gridspec(3, 4, height_ratios=[1.3, 1, 1])
    fig.suptitle("Stage excursion during a focus adjustment", fontweight="bold")
    vmin, vmax = np.percentile(shots, [2, 99.95])
    ref = shots[0].astype(float)
    yi, xi = np.unravel_index(ref.argmax(), ref.shape)
    for i, column in zip((0, 2, 4, 7), range(4)):
        ax = fig.add_subplot(grid[0, column])
        ax.imshow(shots[i], cmap="gray", vmin=vmin, vmax=vmax, interpolation="nearest")
        ax.plot(xi, yi, marker="+", color="#43d6e4", ms=12, mew=1)
        ax.set_title(f"Shutter {i + 1}")
        ax.set_axis_off()
    xs = np.arange(1, 9)
    a = fig.add_subplot(grid[1, :])
    a.plot(
        xs, [s["stage_x_deg"] for s in d["injection"]["samples"]], "o-", color="#7d4485"
    )
    a.set(ylabel="Stage X dial (°)", xticks=xs, yticks=[0, 6, 12], ylim=(-2, 14))
    a.grid(axis="y", alpha=0.25)
    b = fig.add_subplot(grid[2, :], sharex=a)
    b.axhspan(-1, 1, color="#e7f1ef", label="Permitted lateral window")
    b.plot(
        xs,
        [s.get("best_xy_px", [0, 0])[0] for s in row],
        "o-",
        color="#146c78",
        label="Image X displacement",
    )
    b.set(
        xlabel="Shutter within the first 8-frame burst",
        ylabel="Image X shift (px)",
        xticks=xs,
        yticks=[-3, -2, -1, 0, 1],
        ylim=(-3.6, 1.6),
    )
    b.grid(axis="y", alpha=0.25)
    b.text(7.9, 0.55, "Permitted ±1 px", ha="right", color="#315b53", fontsize=10)
    fig.savefig(OUT / "stage-excursion.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    plot()
