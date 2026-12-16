"""Render a dimensioned overview and the saved loaded-reversal study to a two-page PDF."""

from pathlib import Path
import json
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
d = json.loads((OUT / "fit.json").read_text())
plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)
ink = "#173d40"
accent = "#c25729"
muted = "#627071"


def header(fig, title, subtitle):
    fig.text(0.066, 0.92, title, fontsize=23, color=ink, fontweight="bold")
    fig.text(0.067, 0.868, subtitle, fontsize=11, color=muted)


with PdfPages(OUT / "selector-review.pdf") as pdf:
    f = plt.figure(figsize=(11.7, 8.27))
    header(
        f,
        "U-TR30-2  /  push–pull selector",
        "Installation envelope and independent add-on. Drawing dimensions in millimetres.",
    )
    ax = f.add_axes([0.04, 0.29, 0.58, 0.52])
    ax.imshow(plt.imread(OUT / "installed.png"))
    ax.axis("off")
    ax = f.add_axes([0.66, 0.36, 0.31, 0.40])
    ax.set_aspect("equal")
    ax.axis("off")
    ax.add_patch(Rectangle((-87.5, -60.6), 175, 104.1, fc="#dce2dc", ec=ink))
    ax.add_patch(Rectangle((-100, 47), 199, 12, fc=ink))
    ax.add_patch(Rectangle((90, -36), 137, 85, fc="#528382", alpha=0.55))
    ax.plot([88, 163], [-18, -18], color=accent, lw=3)
    ax.scatter([103, 133, 163], [-18] * 3, color=accent)
    ax.set_xlim(-118, 242)
    ax.set_ylim(-134, 90)
    ax.annotate(
        "", (-87.5, -78), (87.5, -78), arrowprops={"arrowstyle": "<->", "color": ink}
    )
    ax.text(0, -95, "175 mm catalogue width", ha="center", fontsize=8)
    ax.text(48, -117, "Plan view  ·  front below", ha="center", fontsize=8, color=muted)
    f.text(
        0.067, 0.245, "Fixture fit limits", fontsize=16, color=ink, fontweight="bold"
    )
    for n, t in enumerate(
        [
            "Opposed padded sidewalls   170–175 mm  •  two M4 adjustment screws",
            "Captured knob   Ø8.0–8.8 × 9.8–10.2 mm  •  shank ≤Ø6.0 mm  •  fork reach adjustment ±3.5 mm",
            "Reference   Evident Microscope Components Guide §9-2 / U-TR30-2  •  field registration and load test required",
        ]
    ):
        f.text(0.067, 0.198 - 0.046 * n, t, fontsize=10, color=ink)
    pdf.savefig(f)
    plt.close(f)
    f = plt.figure(figsize=(11.7, 8.27))
    header(
        f,
        "Rack travel and backlash",
        "The camera, intermediate and ocular detent coordinates must be observed on the fitted head.",
    )
    a = f.add_axes([0.055, 0.44, 0.47, 0.34])
    a.imshow(plt.imread(OUT / "mechanism.png"))
    a.axis("off")
    a = f.add_axes([0.60, 0.49, 0.33, 0.245])
    poses = sorted((int(k), v) for k, v in d["poses"].items())
    a.plot(
        [k for k, v in poses],
        [v["selector_mm"] for k, v in poses],
        color=accent,
        lw=2.2,
    )
    a.set(xlabel="Review frame", ylabel="Selector travel (mm)", ylim=(-4, 65))
    a.spines[["left", "bottom"]].set_color(muted)
    a.set_yticks([0, 30, 60])
    a.grid(axis="y", alpha=0.2)
    f.text(
        0.067,
        0.345,
        "Fit and motion evidence",
        fontsize=16,
        color=ink,
        fontweight="bold",
    )
    rows = [
        ("Loaded reversal", "0.20 mm tooth take-up followed by 0.60 mm fork take-up"),
        (
            "Pinion",
            "20 teeth  /  module 1.25  /  20° pressure angle  /  Ø25 pitch circle",
        ),
        (
            "Neutral tooth clearance",
            f'{d["flank_check"]["continuous_lower_bound_mm"]:.3f} mm continuous geometric lower bound',
        ),
        (
            "Hand access",
            f'Ø15 mm probes  •  wheel {d["hand_access"]["wheel"]["lower_bound_mm"]:.2f} mm  •  clutch {d["hand_access"]["clutch"]["lower_bound_mm"]:.2f} mm',
        ),
        (
            "Evidence",
            "Saved assembly geometry and slicer trials. Hardware qualification remains open.",
        ),
    ]
    for i, (k, v) in enumerate(rows):
        f.text(0.067, 0.29 - 0.049 * i, k, fontweight="bold", color=ink)
        f.text(0.31, 0.29 - 0.049 * i, v, color=muted)
    pdf.savefig(f)
    plt.close(f)
