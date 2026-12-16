"""Draw the independently acquired gauge images and fitted landmarks from an archived run."""

from io import BytesIO
from hashlib import sha256
import json
import math
from pathlib import Path
from zipfile import ZipFile

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent / "review/gauge-comparison"


def main():
    result = json.loads((ROOT / "comparison.json").read_text())
    run_id = result["run_id"]
    with ZipFile(ROOT / "session.zip") as archive:
        events = [
            json.loads(row)
            for row in archive.read(run_id + "/events.jsonl").splitlines()
        ]
        trials = [e["gauge_measurement"] for e in events if "gauge_measurement" in e]
        chosen = [trials[0], *(t for t in trials if t["assessment"]["accepted"])]
        fig, axes = plt.subplots(1, 3, figsize=(12, 5.55), facecolor="#f6f5f0")
        fig.subplots_adjust(left=0.035, right=0.965, top=0.80, bottom=0.22, wspace=0.10)
        for ax, t in zip(axes, chosen, strict=True):
            sample = t["samples"][0]
            a = np.load(
                BytesIO(archive.read(run_id + "/" + sample["raw_frame"])),
                allow_pickle=False,
            )
            assert sha256(memoryview(a).cast("B")).hexdigest() == sample["sha256"]
            h, w = a.shape
            # Display all fields on the same ADC scale. Cell averaging is display-only.
            display = a.reshape(h // 2, 2, w // 2, 2).mean((1, 3))
            ax.imshow(
                display,
                cmap="gray",
                vmin=0,
                vmax=4095,
                interpolation="nearest",
                extent=(-0.5, w - 0.5, h - 0.5, -0.5),
            )
            fit = t["assessment"]
            ax.set_title(
                f"{t['label']['slide_uid']}    ·    {t['objective']}×",
                fontsize=12,
                color="#1b302b",
                loc="left",
                pad=10,
            )
            if fit["accepted"]:
                observation = sample["observation"]
                x, y = np.asarray(observation["rings_px"]).T
                ax.plot(x, y, color="#ef8549", lw=1)
                ax.scatter(x, y, s=42, marker="+", c="#f89758", linewidths=1.3)
                tx, ty = np.asarray(observation["tick_centers_px"]).T
                ax.scatter(tx, ty, s=13, marker="|", c="#40afa6", linewidths=1)
                caption = f"{fit['spacing_um']:.2f} ± {fit['uncertainty_um']:.2f} µm"
                detail = f"{len(tx)} resolved ticks · 3 exposures"
            else:
                caption = "Field too narrow"
                detail = "The agent selected the 10× objective."
            ax.text(
                0,
                -0.08,
                caption,
                transform=ax.transAxes,
                ha="left",
                fontsize=13,
                fontweight="bold",
                color="#203c37",
            )
            ax.text(
                0,
                -0.17,
                detail,
                transform=ax.transAxes,
                ha="left",
                fontsize=9,
                color="#4b635d",
            )
            ax.set_axis_off()
        fig.text(
            0.035,
            0.94,
            "Measuring two marked slides",
            fontsize=20,
            fontweight="bold",
            color="#1a3029",
        )
        fig.text(
            0.035,
            0.878,
            "Native-controller fixture  /  generated 12-bit camera exposures",
            fontsize=10,
            color="#4b635d",
        )
        fig.text(
            0.035,
            0.038,
            f"Second slide minus first   {result['difference_um']:+.2f} µm     ·     Upper bound on modeled standard uncertainty   {math.ceil(100 * result['difference_standard_uncertainty_upper_um']) / 100:.2f} µm",
            fontsize=10,
            color="#314f45",
        )
        fig.savefig(ROOT / "frames.png", dpi=145, facecolor=fig.get_facecolor())
        plt.close(fig)


if __name__ == "__main__":
    main()
