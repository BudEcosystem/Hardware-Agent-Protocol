"""Render the two preserved native frames in the one-build ruled-target fixture review."""

import hashlib
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
import numpy as np

ROOT = Path(__file__).parent / "review" / "field-optics"


def camera_cells(path, meta, expected_hash):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_hash:
        raise ValueError(f"{path} did not match its acquisition receipt")
    if (meta["fourcc"], meta["valid_bit_alignment"], meta["row_padding_bytes"]) != (
        "RGGB",
        "lsb",
        0,
    ):
        raise ValueError(
            "This figure expects the unpacked RGGB reference camera frame."
        )
    dtype = ("<" if meta["byte_order"] == "little" else ">") + "u2"
    h, w = meta["height"], meta["width"]
    frame = np.frombuffer(data, dtype=dtype).reshape(h, w)
    return frame.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))


def main():
    receipt = json.loads((ROOT / "confirmed.json").read_text())
    meta = receipt["camera"]
    start, final = receipt["samples"][0], receipt["samples"][-1]
    if final["phase"] != "confirmation" or receipt["status"] != "confirmed":
        raise ValueError("A confirmed revisit to the selected controls is required")
    maximum = 2 ** meta["valid_bits"] - 1
    colors = ("#936444", "#28736e")
    figure = plt.figure(figsize=(9, 5.95), facecolor="#faf9f5")
    figure.suptitle(
        "What the camera saw as the agent adjusted the optics",
        x=0.07,
        y=0.962,
        ha="left",
        fontsize=17,
        fontweight="bold",
        color="#20312d",
    )
    figure.text(
        0.07,
        0.891,
        f"Simulated ruled slide and camera   ·   {receipt['objective']}× objective   ·   "
        f"{meta['exposure_us'] / 1000:g} ms exposure   ·   fixed gain",
        fontsize=10,
        color="#4e625b",
    )
    grid = figure.add_gridspec(
        2,
        2,
        left=0.09,
        right=0.97,
        top=0.775,
        bottom=0.15,
        hspace=0.62,
        wspace=0.11,
        height_ratios=[1.45, 1],
    )
    profile = figure.add_subplot(grid[1, :], facecolor="#faf9f5")
    for index, (name, item) in enumerate(zip(("initial", "selected"), (start, final))):
        cells = camera_cells(ROOT / (name + ".raw"), meta, item["sha256"])
        axis = figure.add_subplot(grid[0, index])
        # Identical display limits for both images. Show the central half-height
        # of the actual image, at its correct aspect ratio, to reveal edge detail.
        mid = cells.shape[0] // 2
        half_height = cells.shape[0] // 4
        axis.imshow(
            cells[mid - half_height : mid + half_height],
            cmap="gray",
            vmin=0,
            vmax=maximum,
            interpolation="nearest",
            aspect="equal",
        )
        title = f"{'Initial' if index == 0 else 'Confirmed'}    {item['iris_setting']}% iris  ·  {item['condenser_setting']} mm"
        axis.set_title(
            title,
            loc="left",
            fontsize=11.5,
            color=colors[index],
            fontweight="bold",
            pad=8,
        )
        axis.set_axis_off()
        center = cells[mid - 1 : mid + 1].mean(axis=0)
        x = np.arange(len(center)) * 2 + 0.5
        profile.plot(
            x,
            center,
            color=colors[index],
            lw=1.8,
            label="Initial" if index == 0 else "Confirmed",
        )
    profile.set(
        xlim=(0, meta["width"] - 1),
        ylim=(0, maximum),
        xlabel="Horizontal position on the sensor (photosites)",
        ylabel="Raw counts",
    )
    profile.spines[["top", "right"]].set_visible(False)
    profile.grid(axis="y", color="#dce1da", lw=0.7)
    profile.legend(
        loc="upper right", ncol=2, frameon=False, fontsize=9, bbox_to_anchor=(1, 1.28)
    )
    figure.text(
        0.09,
        0.037,
        "Both images use the same 12-bit display scale. The curves average two central rows of Bayer cells.",
        fontsize=9,
        color="#4e625b",
    )
    figure.savefig(ROOT / "optical-response.png", dpi=160)
    plt.close(figure)


if __name__ == "__main__":
    main()
