"""Generate the review drawing from the verified saved-state metrics and Blender views."""

from pathlib import Path
import json

import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Polygon, Rectangle
from matplotlib import image

ROOT = Path(__file__).resolve().parent / "review"
CHECK = json.loads((ROOT / "cartridge-check.json").read_text())
FG = "#213239"
TEAL = "#23685f"
GOLD = "#9b6416"
GREY = "#526973"
plt.rcParams.update({"font.family": "DejaVu Sans", "pdf.fonttype": 42})


def page(title, sub):
    f = plt.figure(figsize=(11.69, 8.27), facecolor="white")
    f.text(0.055, 0.927, title, color=FG, size=23, weight="bold")
    f.text(0.056, 0.889, sub, color=GREY, size=10)
    f.add_artist(
        plt.Line2D([0.055, 0.946], [0.859, 0.859], transform=f.transFigure, color=FG, lw=0.8)
    )
    f.text(0.055, 0.042, "TriAct   /   PM15S-020 cartridge fit study", color=GREY, size=8)
    f.text(0.945, 0.042, "Millimetres  ·  first-article review", color=GREY, size=8, ha="right")
    return f


def figimage(f, box, path):
    a = f.add_axes(box)
    a.imshow(image.imread(ROOT / path))
    a.set_axis_off()


def note(f, x, y, head, lines):
    f.text(x, y, head, size=11, weight="bold", color=FG, va="top")
    f.text(x, y - 0.039, lines, size=9, color=GREY, va="top", linespacing=1.55)


with PdfPages(ROOT / "cartridge-review.pdf") as pdf:
    f = page(
        "Full-length terminal cartridge",
        "PM15S-020   /   Service-side assembly and manual takeover",
    )
    figimage(f, [0.035, 0.39, 0.485, 0.425], "cartridge-open.png")
    figimage(f, [0.518, 0.39, 0.455, 0.425], "clutch-detail.png")
    note(
        f,
        0.055,
        0.358,
        "Service-side assembly",
        "The seat locates the motor pilot, captures the flange nuts and\n"
        "guides four Ø0.53 leads through separate Ø0.92 passages.\n"
        "Two mounting bosses support the removable optical head.",
    )
    note(
        f,
        0.53,
        0.358,
        "Motor and clutch exposed",
        "Full-length pins and their joint envelopes face the stepped collar.\n"
        "The steel fork and removable thumb cap shift the D-drive collar.\n"
        "Three face dogs couple it to the 45T idler in powered mode.",
    )
    f.add_artist(
        plt.Line2D([0.055, 0.946], [0.196, 0.196], transform=f.transFigure, color="#bccdcb", lw=0.8)
    )
    f.text(
        0.055,
        0.141,
        f"{CHECK['limiting_nominal']['nominal_mm']:.3f} mm",
        color=TEAL,
        size=20,
        weight="bold",
    )
    f.text(0.055, 0.102, "Nominal collar-to-package minimum", color=GREY, size=9)
    f.text(
        0.405,
        0.141,
        f"{CHECK['limiting_after_allowance']['residual_mm']:.3f} mm",
        color=TEAL,
        size=20,
        weight="bold",
    )
    f.text(0.405, 0.102, "Remaining with opposing allowances", color=GREY, size=9)
    f.text(0.75, 0.141, "2.35 mm", color=TEAL, size=20, weight="bold")
    f.text(0.75, 0.102, "Full manual selector travel", color=GREY, size=9)
    pdf.savefig(f)
    plt.close(f)

    f = page(
        "Drive and clearance dimensions",
        "Spindle centre at X = 0, Y = 0   /   Motor axis at X = −15.50, Y = 0",
    )
    ax = f.add_axes([0.07, 0.445, 0.39, 0.36])
    profile = [
        (3.18, 28.95),
        (3.18, 34.06),
        (4.78, 34.06),
        (4.78, 33.00),
        (3.90, 33.00),
        (3.90, 31.16),
        (4.78, 31.16),
        (4.78, 30.77),
        (5.60, 30.77),
        (5.60, 30.26),
        (5.55, 30.26),
        (5.55, 28.95),
        (4.61, 28.95),
        (4.61, 30.26),
        (3.18, 30.26),
    ]
    # Project the dog and collar over all angles; collar bore is below R3.18 at the D flat.
    for zoff, face, edge, label in [
        (2.35, "#deebe8", TEAL, "Released"),
        (0, "#f1d9af", GOLD, "Engaged"),
    ]:
        ax.add_patch(
            Polygon(
                [(x, z + zoff) for x, z in profile],
                closed=True,
                facecolor=face,
                alpha=0.84,
                edgecolor=edge,
                lw=1.2,
                label=label,
            )
        )
    ax.add_patch(
        Rectangle((4.70, 28.65), 0.90, 1.50, facecolor="#344f5b", alpha=0.75, label="Fixed dog")
    )
    ax.set(
        xlim=(2.9, 6.3),
        ylim=(28.35, 36.85),
        xlabel="Spindle radius (mm)",
        ylabel="Z from host (mm)",
    )
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(alpha=0.15)
    ax.tick_params(labelsize=8)
    ax.legend(loc="upper right", fontsize=7, frameon=False)
    f.text(
        0.071,
        0.383,
        "Radial projection of dogs in alternating angular sectors.",
        size=8,
        color=GREY,
    )
    f.text(0.515, 0.796, "Full-rotation packages", size=12, weight="bold", color=FG)
    f.text(0.515, 0.753, "Moving member", size=9, color=GREY)
    f.text(0.79, 0.753, "Nominal", size=9, color=GREY, ha="right")
    f.text(0.944, 0.753, "After allowance", size=9, color=GREY, ha="right")
    rows = [
        (
            "Sliding collar",
            CHECK["limiting_nominal"]["nominal_mm"],
            CHECK["limiting_after_allowance"]["residual_mm"],
        )
    ]
    labels = ["Idler and fixed dogs", "Pinion and clamp", "Encoder wheel and track", "Handwheel"]
    rows.extend(
        (label, val["nominal_at_limiting_part_mm"], val["worst_residual_mm"])
        for label, val in zip(labels, CHECK["other_full_revolutions"].values())
    )
    for i, (label, nom, res) in enumerate(rows):
        yy = 0.706 - i * 0.042
        f.text(0.515, yy, label, size=9, color=FG)
        f.text(0.79, yy, f"{nom:.3f}", size=9, color=FG, ha="right")
        f.text(0.944, yy, f"{res:.3f}", size=9, color=TEAL, ha="right")
    f.text(
        0.515,
        0.444,
        "Radial / axial allowances in the envelope calculation",
        size=9.5,
        weight="bold",
        color=FG,
    )
    f.text(
        0.515,
        0.403,
        "Rigid surfaces  0.30 / 0.38 mm     Guided wire  0.42 / 0.50 mm",
        size=8.8,
        color=GREY,
    )
    f.add_artist(
        plt.Line2D([0.055, 0.946], [0.347, 0.347], transform=f.transFigure, color="#bccdcb", lw=0.8)
    )
    note(
        f,
        0.055,
        0.305,
        "Motor and gearing",
        "Motor face Z29.35. Specify 6.50 ±0.50 shaft projection.\n"
        "The split hub accepts a straight Ø1.50 shaft and a transverse\n"
        "M1.2 pinch screw. Qualify the metal joint and retention torque.",
    )
    note(
        f,
        0.515,
        0.305,
        "Manual coupling and feedback",
        "The nominal dog overlap is 1.20. The D flat lies 2.32 from\n"
        "shaft centre. Two reflective packages lie on R7.00 at 18.75°\n"
        "separation with 0.50 optical standoff to the 24-period track.",
    )
    f.text(
        0.055,
        0.102,
        "The former shortened-terminal fit study measured 0.134 mm nominal. Full-length pins intersected its shifting flange.",
        size=9,
        color=FG,
    )
    pdf.savefig(f)
    plt.close(f)
