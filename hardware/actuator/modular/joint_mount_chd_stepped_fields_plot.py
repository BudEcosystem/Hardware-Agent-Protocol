"""Plot measured dial travel and raw detector images from the paired microscope trials."""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

from joint_mount_chd_stepped_fields_verify import OUT, CASE, read, dial_values


def plot(out):
    dim = out / "guarded-fields/indexed-offset-dim"
    other = out / "guarded-fields/offset-substitution"
    audit = read(out / "verification.json")
    verified = audit["guarded_fields"]["indexed-offset-dim"]["exposure_limit"][
        "verified_gain_frames"
    ]
    fig = plt.figure(figsize=(10.5, 7.6), layout="constrained")
    grid = fig.add_gridspec(2, 6, height_ratios=[1, 1.1])
    images = [
        (
            other,
            read(other / "parked-gate.json")["frames"][1],
            "Substituted field at park",
        ),
        (dim, verified[0], "Zeiss FS050, lower illumination"),
        (dim, verified[1], "Zeiss FS050, higher illumination"),
    ]
    top = []
    for i, (path, frame, title) in enumerate(images):
        ax = fig.add_subplot(grid[0, 2 * i : 2 * i + 2])
        with Image.open(path / "frames" / (frame + ".png")) as image:
            pixels = np.array(image)
        im = ax.imshow(
            pixels,
            origin="upper",
            vmin=0,
            vmax=3100,
            cmap="gray",
            interpolation="nearest",
        )
        top.append(ax)
        ax.set(title=title, xlabel=f"Peak {int(pixels.max())} DN")
        ax.set_xticks([])
        ax.set_yticks([])
    fig.colorbar(im, ax=top, shrink=0.8, label="Raw detector counts (DN)")
    focus = fig.add_subplot(grid[1, :3])
    stage = fig.add_subplot(grid[1, 3:])
    for label, case, style in [
        ("Previous", "previous-controller", "o-"),
        ("Revised", "current-controller", "x--"),
    ]:
        p = out / case / CASE
        (plan,) = read(p / "camera-steps.json")
        samples = [dial_values(s["dials"]) for s in plan["steps"]]
        at = dial_values(plan["before_dials"])
        for ax, axis in [(focus, "focus"), (stage, "stage_x")]:
            ax.plot(
                range(len(samples) + 1),
                [at[axis]] + [s[axis] for s in samples],
                style,
                label=label,
                lw=2,
                ms=7,
            )
    focus.set(
        title="Focus travel before request ended", ylabel="Observed focus dial (°)"
    )
    stage.axhspan(-0.05, 0.05, color="grey", alpha=0.2, label="±0.05° test window")
    stage.set(
        title="Unselected X dial after imposed slip", ylabel="Observed X dial (°)"
    )
    for ax in [focus, stage]:
        ax.set(xlabel="Completed arm wrist steps", xticks=range(9))
        ax.grid(alpha=0.25)
        ax.legend()
    fig.savefig(out / "microscope-comparison.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, default=OUT, nargs="?")
    plot(p.parse_args().folder)
