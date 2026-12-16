"""Plot the recorded raw camera planes and spindle positions from one native simulation."""

import hashlib
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent / "review"
ORDER = (
    "ocular_initial",
    "camera_narrow",
    "camera_open",
    "ocular_return",
    "camera_return",
)
TITLES = (
    "Eyepieces",
    "Camera · narrow iris",
    "Camera · open iris",
    "Eyepieces again",
    "Camera again",
)


def plate(data, keys, titles, heading, subtitle, filename):
    source = ROOT / data["frame_archive"]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == data["archive_sha256"]
    sheet = plt.figure(figsize=(2.7 * len(keys), 4.25), facecolor="#f6f6f2")
    text = "#192d2c"
    sheet.text(0.04, 0.88, heading, fontsize=25, color=text, weight="medium")
    sheet.text(
        0.04,
        0.79,
        subtitle,
        fontsize=12,
        color="#415753",
    )
    xs = 0.04 + np.arange(len(keys)) * (0.94 / len(keys))
    with np.load(source) as archive:
        for x, key, title in zip(xs, keys, titles):
            raw = archive[key]
            rec = data["frames"][key]
            assert hashlib.sha256(raw.tobytes()).hexdigest() == rec["sha256"]
            assert np.median(raw) == rec["median"]
            ax = sheet.add_axes([x, 0.20, 0.82 / len(keys), 0.53])
            ax.imshow(raw, cmap="gray", vmin=0, vmax=4095, interpolation="nearest")
            ax.set_anchor("W")
            ax.axis("off")
            box = ax.get_position()
            sheet.text(box.x0, 0.136, title, fontsize=12.5, weight="bold", color=text)
            sheet.text(
                box.x0,
                0.075,
                f"Median {rec['median']:,.0f} counts",
                fontsize=11,
                color="#415753",
            )
    sheet.savefig(ROOT / filename, dpi=155)
    plt.close(sheet)


def main():
    data = json.loads((ROOT / "Optical-tour.json").read_text())
    plate(
        data,
        ORDER,
        TITLES,
        "What reached the camera",
        "Simulated Gemko microscope   ·   Five independent exposures   ·   One shared 12-bit brightness scale",
        "Camera-evidence.png",
    )
    plate(
        data,
        ("camera_return", "condenser_lowered", "condenser_raised", "condenser_return"),
        ("Nominal · 0 mm", "Lowered · −2 mm", "Raised · +2 mm", "Returned · 0 mm"),
        "How condenser height changes the field",
        "Simulated Gemko microscope   ·   Fixed lamp and iris   ·   One shared 12-bit brightness scale",
        "Condenser-evidence.png",
    )


if __name__ == "__main__":
    main()
