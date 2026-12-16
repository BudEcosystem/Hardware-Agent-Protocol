"""Publish a dimensioned front elevation and supply allocation from the rail CAD."""

import json
from pathlib import Path
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle, Circle

OUT = Path(__file__).parent / "generated/post-mount/dynamic-loads/power"
INK, TEAL = "#223746", "#28726b"


def drawing():
    poses = json.loads((OUT / "layout/placement.json").read_text())
    with PdfPages(OUT / "reserve-panel.pdf") as pdf:
        fig, ax = plt.subplots(figsize=(9, 7))
        ax.set_aspect("equal")
        ax.add_patch(Rectangle((-100, 0), 200, 205, fill=False, linewidth=2))
        ax.add_patch(Rectangle((-90, 72.5), 180, 35, color="#d2dce0"))
        for x in (-92, 92):
            for z in (8, 197):
                ax.add_patch(Circle((x, z), 2.75, fill=False))
        for x in (-85, 85):
            ax.add_patch(Circle((x, 90), 2.25, fill=False))
        for (name, source, m), label in zip(
            poses[2:], ["24 V buffer", "J1 + J2", "J3 + J4"], strict=True
        ):
            x, z = m[0][3], m[2][3]
            w = 64 if source == "UF20" else 32
            ax.add_patch(Rectangle((x, z), w, 124, facecolor="#e4f0ed", edgecolor=TEAL))
            ax.text(
                x + w / 2,
                z + 62,
                source + "\n" + label,
                ha="center",
                va="center",
                fontsize=9,
            )
        ax.text(0, 177, "53 mm upper air space", ha="center")
        ax.text(0, 11, "28 mm lower air space", ha="center")
        ax.set(
            xlim=(-115, 115),
            ylim=(-4, 215),
            xlabel="Plate X (mm)",
            ylabel="Plate Z (mm)",
        )
        fig.suptitle(
            "Low-voltage reserve rail • packing study", fontweight="bold", color=INK
        )
        fig.text(
            0.075,
            0.015,
            "Plate 200 × 205 × 3 mm    |    4 × Ø5.5 at X ±92, Z 8 / 197    |    2 × Ø4.5 at X ±85, Z 90\n"
            "TS35 rail 180 mm long    |    16 mm module gaps    |    Front projection 109.5 mm    |    Cable space requires sample check",
            fontsize=9,
        )
        fig.subplots_adjust(bottom=0.16)
        pdf.savefig(fig)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(10, 6))
        ax.set(xlim=(0, 11), ylim=(0, 7))
        ax.axis("off")

        def block(x, y, w, label):
            ax.add_patch(
                Rectangle((x, y - 0.42), w, 0.84, facecolor="#e4f0ed", edgecolor=TEAL)
            )
            ax.text(
                x + w / 2, y, label, ha="center", va="center", fontsize=9, color=INK
            )

        def arrow(x1, y1, x2, y2):
            ax.annotate(
                "",
                xy=(x2, y2),
                xytext=(x1, y1),
                arrowprops=dict(arrowstyle="->", color=INK, linewidth=1.2),
            )

        block(0.2, 5.9, 2.8, "Qualified motor supply\nselection open")
        block(4.15, 5.9, 2.8, "Four drive power stages\n20 usable J / axis scenario")
        block(8.2, 5.9, 2.6, "Four FHA actuators\nmotor windings")
        arrow(3, 5.9, 4.15, 5.9)
        arrow(6.95, 5.9, 8.2, 5.9)
        block(0.2, 3, 2.8, "24 V source + UF20.241\nready before motion")
        for y, label, endpoint in [
            (4.45, "Direct distribution", "X2 × 4 and local\ncontroller / readback"),
            (3, "CD5.241 pair A", "J1 / J2 X13 feeds\nswitched brake outputs"),
            (1.55, "CD5.241 pair B", "J3 / J4 X13 feeds\nswitched brake outputs"),
        ]:
            block(4.15, y, 2.8, label)
            block(8.2, y, 2.6, endpoint)
            arrow(3, 3, 4.15, y)
            arrow(6.95, y, 8.2, y)
        ax.text(
            0.2,
            0.45,
            "Functional allocation only. Verify independent upstream loss timing, each brake current transition,\n"
            "motor-bus voltage, controller voltage and restored-power inhibit on the restrained article.",
            fontsize=10,
            color=INK,
        )
        fig.suptitle("Pickup cabinet • power domains", fontweight="bold", color=INK)
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    drawing()
