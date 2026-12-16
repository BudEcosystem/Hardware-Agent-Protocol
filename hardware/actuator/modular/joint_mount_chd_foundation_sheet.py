"""Illustrated mounting and load sheet from CAD renders and computed reactions."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20/foundation"
INK = "#183b43"
SEA = "#37727d"
GOLD = "#ad783c"


def note(fig, x, y, title, lines):
    fig.text(x, y, title, fontsize=12, color=INK, weight="bold")
    fig.text(x, y - 0.025, lines, fontsize=9.8, color=INK, va="top", linespacing=1.48)


def draw():
    fit = json.loads((OUT / "fit.json").read_bytes())
    loads = json.loads((OUT / "static-reactions.json").read_bytes())
    fe = json.loads((OUT / "elasticity.json").read_bytes())
    reg = json.loads((OUT / "registration.json").read_bytes())
    with PdfPages(OUT / "mounting-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.065,
            0.92,
            "TriAct root mounting assembly",
            fontsize=24,
            weight="bold",
            color=INK,
        )
        fig.text(
            0.065,
            0.88,
            "Four-axis CHD pickup  /  Stationary bench hardware  /  Dimensions in millimetres",
            fontsize=12,
            color=SEA,
        )
        for i, (n, title) in enumerate(
            [
                ("installed", "Installed root joint"),
                ("exploded", "Separated mounting stack"),
            ]
        ):
            a = fig.add_axes([0.065 + i * 0.46, 0.34, 0.415, 0.49])
            a.imshow(plt.imread(OUT / (n + ".png")))
            a.axis("off")
            a.set_title(title, color=INK, fontsize=12)
        note(
            fig,
            0.065,
            0.29,
            "Aluminium foot",
            "Retain the TA90-A pilot, diamond key and four M6 seam taps.\nMachine four through scallops, Ø16 on Ø136 PCD, clocked 45°.\nMinimum modeled head and washer clearances are 3 and 2 mm.",
        )
        note(
            fig,
            0.53,
            0.29,
            "Steel support plate",
            "180 × 180 × 12 with central Ø56 opening. Four Ø6.6 holes on\nØ116 PCD accept screws from below. Four Ø9 frame holes lie\non a 150 mm square. Provide access below the center and screws.",
        )
        fig.text(
            0.065,
            0.085,
            "The arm and loose plate tip under gravity in every sampled pose. Frame restraint is part of this installation.",
            fontsize=12,
            weight="bold",
            color=INK,
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.065,
            0.92,
            "Bench reactions and socket movement",
            fontsize=24,
            weight="bold",
            color=INK,
        )
        fig.text(
            0.065,
            0.875,
            "155 arm poses  /  0.25 kg payload  /  10 N tool force  /  25 and 50 mm flange offsets",
            fontsize=12,
            color=SEA,
        )
        a = fig.add_axes([0.07, 0.355, 0.39, 0.45])
        a.add_patch(Rectangle((-90, -90), 180, 180, fill=False, edgecolor=INK, lw=2))
        a.add_patch(Circle((0, 0), 70, fill=False, edgecolor=GOLD, lw=1.8))
        a.add_patch(Circle((0, 0), 28, fill=False, edgecolor=SEA, lw=1.8))
        from math import sqrt

        points = [
            (p, p2)
            for p in (-40 / sqrt(2), 40 / sqrt(2))
            for p2 in (-40 / sqrt(2), 40 / sqrt(2))
        ]
        for k, group in enumerate(
            [
                points,
                fit["dimensions"]["foot_anchor_xy_mm"],
                fit["dimensions"]["frame_bolt_xy_mm"],
            ]
        ):
            for x, y in group:
                a.add_patch(Circle((x, y), (3, 3.3, 4.5)[k], color=(INK, GOLD, SEA)[k]))
        a.set(
            xlim=(-99, 99),
            ylim=(-99, 99),
            aspect="equal",
            xlabel="Base X (mm)",
            ylabel="Base Y (mm)",
            title="Three mounting patterns, seen from above",
        )
        groups = loads["groups"]
        vals = [
            groups[k]["uplift_n"] for k in ("root-seam", "foot-anchors", "frame-bolts")
        ]
        a = fig.add_axes([0.55, 0.53, 0.37, 0.225])
        a.barh([2, 1, 0], vals, color=[INK, GOLD, SEA])
        a.set_yticks([2, 1, 0], ["Root seam", "Foot anchors", "Frame bolts"])
        a.set_xlabel("Maximum equivalent uplift per position (N)")
        a.set_xlim(0, 1040)
        for y, v in zip([2, 1, 0], vals):
            a.text(v + 16, y, f"{v:.0f}", va="center", fontsize=10)
        for t in ("top", "right", "left"):
            a.spines[t].set_visible(False)
        note(
            fig,
            0.55,
            0.413,
            "Frame assumption",
            "Four rigid, preloaded 30 × 30 corner supports. Base reactions\nassume identical stiffness within each fastener group. Actual\nframe compliance, joint slip and preload need measurement.",
        )
        disp = fe["refinements"][-1]["maximum_lateral"]["lateral_mm"]
        grav = reg["peak_lateral"]["lateral_mm"]
        note(
            fig,
            0.065,
            0.235,
            "Relative positioning",
            f"Under a 10 N force, the foot and plate add up to {disp * 1000:.1f} µm lateral\nfree-socket movement. After registering once at home, changing\narm weight distribution adds up to {grav * 1000:.1f} µm in the sampled poses.",
        )
        note(
            fig,
            0.55,
            0.235,
            "Stability",
            "The projected center of mass falls 122 to 232 mm beyond\nthe loose plate edge over the sampled poses. The installed\nbench and its floor support need a separate tipping check.",
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    draw()
