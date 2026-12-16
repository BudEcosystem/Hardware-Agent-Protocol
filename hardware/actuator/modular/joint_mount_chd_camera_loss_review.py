"""Plot measured post-fault dial travel from the four model-backed camera-loss runs."""

from datetime import datetime
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt

OUT = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/arrangement-screen/mount-cone/microscope/camera-loss"
)
LABELS = [
    ("transient", "One 60° command · brief outage", "#24528B", "o"),
    ("persistent", "One 60° command · persistent outage", "#23766A", "^"),
    ("stepped-first", "7.5° commands · first burst failed", "#AA4C28", "s"),
    ("stepped-second", "7.5° commands · second burst failed", "#7D4275", "D"),
]


def plot():
    fig, ax = plt.subplots(figsize=(9, 4.8), layout="constrained")
    for name, label, color, marker in LABELS:
        root = OUT / name
        with (
            root / "indexed-offset-bright/executed-turn-readback.json"
        ).open() as stream:
            samples = json.load(stream)["dial_samples"]
        result = json.loads((root / "verification.json").read_bytes())
        times = [datetime.fromisoformat(r["acquiredAt"]) for r in samples]
        dial = [json.loads(r["value"])["focus"] for r in samples]
        elapsed = [(t - times[0]).total_seconds() for t in times]
        diff = [dial[0] - x for x in dial]
        assert abs(diff[-1] + result["additional_focus_travel_deg"]) < 1e-9
        ax.plot(
            elapsed,
            diff,
            color=color,
            marker=marker,
            markersize=5,
            linewidth=1.7,
            label=label,
        )
    ax.set(
        xlabel="Seconds after the first post-fault spindle read (host clock)",
        ylabel="Additional focus travel (degrees)",
        ylim=(-1, 57),
    )
    ax.set_title(
        "Focus kept moving after the camera operation failed", loc="left", pad=12
    )
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=0.25)
    ax.legend(frameon=False, loc="center left", bbox_to_anchor=(0.005, 0.73))
    fig.savefig(OUT / "post-fault-travel.png", dpi=170)
    plt.close(fig)


if __name__ == "__main__":
    plot()
