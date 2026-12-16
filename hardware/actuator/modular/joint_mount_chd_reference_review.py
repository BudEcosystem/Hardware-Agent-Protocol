"""Plot the replay envelope and the separately enrolled live-model microscope results."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.colors import PowerNorm
import numpy as np
from PIL import Image

from joint_mount_chd_reference_trial import OUT, ROOT, CASES, read
from joint_mount_chd_seat_trial import CASES as SEATS


def review():
    replay = read(OUT / "replay.json")
    names = list(replay["summary"])
    with PdfPages(OUT / "reference-review.pdf") as doc:
        fig, axs = plt.subplots(1, 2, figsize=(11.7, 8.3))
        fig.subplots_adjust(top=0.7, bottom=0.28, left=0.17, right=0.97, wspace=0.18)
        fig.text(0.055, 0.91, "Joint references on a shared CAN bus", fontsize=26)
        fig.text(
            0.055,
            0.84,
            "Four-axis CHD-20-100  |  72 recorded operations  |  180,002 dynamics steps per schedule",
            fontsize=14,
        )
        for ax, key, title in zip(
            axs,
            ("max_timed_tool_mm", "max_shutter_wrist_deg"),
            (
                "Tool position at matched time (mm)",
                "Wrist angle at 336 shutters (degrees)",
            ),
        ):
            vals = [replay["summary"][n]["all"][key] for n in names]
            bars = ax.barh(
                names, vals, color=["#a85434", "#12647a", "#a85434", "#12647a"]
            )
            ax.bar_label(
                bars, labels=[f"{v:.3f}" for v in vals], padding=3, fontsize=12
            )
            ax.set_xlim(0, max(vals) * 1.27)
            ax.set_title(title, fontsize=12)
            ax.invert_yaxis()
            if ax is axs[1]:
                ax.tick_params(labelleft=False)
            ax.spines[["top", "right"]].set_visible(False)
        fig.text(
            0.055,
            0.16,
            "Changes are relative to the original simulated trajectory at the same time. The 60 mm work point is fixture-specific.",
            fontsize=11,
        )
        fig.text(
            0.055,
            0.11,
            "Assumed host delay 700 µs, receiver clock offsets ±200 µs and two reserved frames per joint. Buffering preloads two cycles.",
            fontsize=10,
        )
        fig.text(
            0.055,
            0.075,
            "500 kbit/s except the 500 Hz case at 1 Mbit/s. The proposed packet and local interpolation require verification on a real drive.",
            fontsize=10,
        )
        doc.savefig(fig)
        plt.close(fig)

        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.055,
            0.91,
            "Microscope work orders with sampled joint commands",
            fontsize=22,
        )
        fig.text(
            0.055,
            0.84,
            "Live Qwen2.5-VL 3B decisions, four simulated knobs, real specimen volumes, leased HMS motion",
            fontsize=13,
        )
        for i, n in enumerate([*CASES, *SEATS]):
            row = read(OUT / (n + "-audit.json"))
            live = read(ROOT / n / "result.json")
            y = 0.72 - 0.133 * i
            frames = read(ROOT / n / "replay.json")["frames"]
            latest = max(frames, key=lambda f: int(f["frame_id"].rsplit("-", 1)[1]))
            image_id = latest["frame_id"]
            pixels = np.array(Image.open(ROOT / n / "frames" / (image_id + ".png")))
            ax = fig.add_axes((0.055, y - 0.036, 0.061, 0.079))
            ax.imshow(
                pixels,
                cmap="gray",
                norm=PowerNorm(0.5, vmin=0, vmax=max(1, pixels.max())),
            )
            ax.axis("off")
            fig.text(0.138, y + 0.011, n, fontsize=13, weight="bold")
            receipt = row["replay"]
            fig.text(
                0.138,
                y - 0.022,
                f'{row["frames"]} shutters, {len(live["arm_moves"])} operations, {receipt["model_decisions"]} model decisions',
                fontsize=10,
            )
            result = live["answer"]["outcome"]
            detail = (live["arm_moves"][-1].get("error") or {}).get("message") or row[
                "final_phase"
            ]
            fig.text(
                0.59,
                y + 0.011,
                result,
                fontsize=13,
                color="#12647a" if row["passed"] else "#94492e",
            )
            fig.text(0.59, y - 0.022, detail[:62], fontsize=9.3)
        fig.text(
            0.055,
            0.060,
            "Image crops use an individual display scale. The unchanged seat gate is 0.050 mm. Encoder-grid seating chooses adjacent joint codes.",
            fontsize=10,
        )
        doc.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    review()
