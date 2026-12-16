"""Dimensioned rack F installation sheet in arm-base coordinates."""

import json
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

from rack_frame import OUT, members


def sheets():
    config = json.loads((OUT / "installation.json").read_text())
    parts = list(members(config["anchors_mm"]))
    with PdfPages(OUT / "installation.pdf") as pdf:
        fig, axes = plt.subplots(1, 2, figsize=(11.7, 8.3))
        fig.subplots_adjust(top=0.84, bottom=0.2, wspace=0.28)
        fig.suptitle(
            "TA90-A   /   Fixed support for the loaded microscope arm", fontsize=17
        )
        for ax, (i, j), title in zip(
            axes, [(0, 1), (0, 2)], ["Plan  ·  X / Y", "Elevation  ·  X / Z"]
        ):
            for part in parts:
                lo, hi = part.low, part.high
                socket = part.axis is None
                ax.add_patch(
                    Rectangle(
                        (lo[i], lo[j]),
                        hi[i] - lo[i],
                        hi[j] - lo[j],
                        facecolor="#bb602a" if socket else "#d1dce0",
                        edgecolor="#334b56",
                        lw=0.6,
                    )
                )
            ax.scatter([0], [0], s=28, color="black", marker="+")
            ax.set(
                xlim=(-1100, 1100),
                ylim=(-1100 if j == 1 else -50, 1100 if j == 1 else 2300),
                xlabel="X  (mm)",
                ylabel=("Y" if j == 1 else "Z") + "  (mm)",
                title=title,
                aspect="equal",
            )
            ax.grid(alpha=0.2)
        fig.text(
            0.07,
            0.12,
            "All dimensions in mm from the arm-base datum. Column centres lie at X and Y ±1000. Overall envelope 2040 × 2040 × 2200.",
        )
        fig.text(
            0.07,
            0.085,
            "Roof underside Z2120. The frame BOM gives the two opposite corners, cut length and hollow section of every tube.",
        )
        fig.text(
            0.07,
            0.05,
            "Design study. Welds, foot anchors, termination internals and measured cable stock require qualification.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(11.7, 8.3))
        ax.axis("off")
        fig.suptitle("Fixed terminations and free working lengths", fontsize=17, y=0.94)
        rows = []
        for i, pair in enumerate(config["anchors_mm"]):
            for k, (x, y, z) in enumerate(pair):
                name = f"J{i + 1}-{('motor', 'feedback')[k]}"
                rows.append(
                    [
                        name,
                        config["clocks"][i],
                        int(x),
                        int(y),
                        int(z),
                        int(config["lengths_mm"][i][k]),
                        240 if name in config["sleeves"]["long_leads"] else 120,
                    ]
                )
        table = ax.table(
            cellText=rows,
            colLabels=[
                "Lead",
                "Clock × 90°",
                "X mm",
                "Y mm",
                "Z mm",
                "Free cut mm",
                "Sleeve mm",
            ],
            cellLoc="center",
            bbox=[0.02, 0.24, 0.96, 0.72],
        )
        table.auto_set_font_size(False)
        table.set_fontsize(10)
        for (row, _), cell in table.get_celld().items():
            cell.set_edgecolor("#c3ced1")
            if row == 0:
                cell.set_facecolor("#dce6e9")
        ax.text(
            0.02,
            0.17,
            "Clock about the positive stator Z axis from the registered joint input frame. Free cut includes the sleeve.",
        )
        ax.text(
            0.02,
            0.11,
            "J4 motor and J5 motor drops are offset −240 and −60 in X. J5 motor housing centre is offset −8 in X and Y from its pivot.",
        )
        ax.text(
            0.02,
            0.05,
            "The compact stack repeats six joints and five elbows. The extended stack adds two straight links at the distal flange.",
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    sheets()
