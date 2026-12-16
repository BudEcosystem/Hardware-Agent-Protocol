"""Installation review from the exported arm, panel dimensions and elastic solutions."""

import json

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle, PathPatch
from matplotlib.path import Path
import numpy as np

from joint_mount_chd_cabinet import LANES
from joint_mount_chd_cabinet_guide import (
    DEST,
    FIRST,
    INNER,
    OUTER,
    STATIONS,
    radial,
    route,
)


def sheet(title):
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(0.06, 0.93, title, fontsize=23, color="#123a49")
    return fig


def plot_area(fig, rect, title, xlabel, ylabel):
    ax = fig.add_axes(rect, aspect="equal")
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
    ax.grid(alpha=0.2)
    return ax


def run():
    with PdfPages(DEST / "cabinet-review.pdf") as pdf:
        fig = sheet("Four-axis CHD arm and fixed cabinet approach")
        for x, width, filename in [
            (0.025, 0.52, "installed-arm"),
            (0.55, 0.43, "cabinet-detail"),
        ]:
            ax = fig.add_axes((x, 0.30, width, 0.57))
            ax.imshow(plt.imread(DEST / (filename + ".png")))
            ax.axis("off")
        fig.text(
            0.07,
            0.24,
            "Four 6.30 mm jackets on 10 mm centers. The stator clamp and cabinet carrier set the boundary tangents.",
            fontsize=12,
        )
        fig.text(
            0.07,
            0.17,
            "Per branch     107.86 mm guided arc  +  194.31 mm free span  +  18 mm grip  +  2 mm panel",
            fontsize=12,
        )
        fig.text(
            0.07,
            0.11,
            "177.83 mm remains inside the cabinet allowance. Confirm the internal route and actual terminal before cutting.",
            fontsize=11,
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = sheet("Cabinet panel and bend-support installation")
        ax = plot_area(
            fig,
            [0.09, 0.33, 0.35, 0.48],
            "Panel face and fastener centers",
            "Panel lateral (mm)",
            "Panel vertical (mm)",
        )
        ax.add_patch(Rectangle((-54, -45), 108, 90, fill=False))
        a = np.linspace(-np.pi / 2, np.pi / 2, 80)
        outline = np.vstack(
            [
                np.c_[17 + 6 * np.cos(a), 6 * np.sin(a)],
                np.c_[-17 - 6 * np.cos(a), -6 * np.sin(a)],
            ]
        )
        ax.add_patch(PathPatch(Path(np.vstack([outline, outline[0]])), fill=False))
        for u in (-24, 24):
            ax.add_patch(Circle((u, -15), 2.2, fill=False))
        for u in LANES:
            ax.add_patch(Circle((u, 0), 3.15, fill=False, color="teal"))
        ax.set(xlim=(-58, 58), ylim=(-50, 50))
        ax = plot_area(
            fig,
            [0.55, 0.33, 0.38, 0.48],
            "Cable support cheek in the base frame",
            "Base X (mm)",
            "Base Z (mm)",
        )
        for r in (INNER, FIRST, OUTER):
            ax.plot(
                *radial(r, np.linspace(0, 120, 121)),
                color="teal" if r == FIRST else "#344b54",
            )
        for angle in (0, 120):
            ax.plot(
                *np.stack([radial(INNER, angle), radial(OUTER, angle)]).T,
                color="#344b54",
            )
        for angle in STATIONS:
            ax.add_patch(Circle(radial(FIRST - 8.3, angle), 2.2, fill=False))
        ax.axhline(0, color="#666", lw=1)
        fig.text(
            0.07,
            0.23,
            "Panel coupon 108 × 90 × 2 mm. Center slot 46 × 12 mm. Two Ø4.4 mm panel holes on 48 mm centers, 15 mm below the slot.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.17,
            "The 120° guide has a 51.5 mm pitch radius and Ø6.8 mm grooves. Two Ø4.4 mm tie holes lie at 65° and 115° on R43.2.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.11,
            "Bracket foot seats at Z0. Two Ø5.5 mm frame holes at (−139, −45) and (−101, −45) mm in base XY. Verify the landing on site.",
            fontsize=11,
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = sheet("A compliant cable changes the permitted stand height")
        ax = plot_area(
            fig,
            [0.09, 0.39, 0.84, 0.45],
            "Third channel at Y = +5 mm",
            "Base X (mm)",
            "Base Z (mm)",
        )
        edges = route(5)
        nominal = np.vstack([e.at(np.linspace(0, 1, 100)) for e in edges])
        ax.plot(
            nominal[:, 0], nominal[:, 2], label="Design centerline", color="#166a7c"
        )
        result = json.loads((DEST / "elastic-witness.json").read_bytes())
        with np.load(DEST / "guided-curves.npz") as data:
            u, z = data[result["preflight"]["case"]].T * 1000
        ax.plot(-u, z, "--", label="Relaxed centerline", color="#b34012")
        ax.add_patch(
            Rectangle(
                (-211, 0), 12, 35, alpha=0.4, color="#446576", label="35 mm stand"
            )
        )
        ax.add_patch(
            Rectangle(
                (-211, 35),
                12,
                6,
                alpha=0.5,
                color="#d99840",
                label="Extension to 41 mm",
            )
        )
        ax.set(xlim=(-255, -140), ylim=(-1, 73))
        ax.legend(loc="upper right", fontsize=8)
        fig.text(
            0.07,
            0.29,
            "At 41 mm the nominal jacket clears by 0.96 mm. Reconstructing the limiting rod elements gives 1.00 mm³ of solid overlap.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.22,
            "At 35 mm the 40-case stand clearance bound is 4.60 mm. The native solid for the limiting cable shape clears by 4.64 mm.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.15,
            "Assumed cable mass 60 g/m. Uniform bending stiffness 0.001–0.100 N·m². Exposed length varied by ±1 mm.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.09,
            "Survey centerlines, floor and support heights. Measure springback, stiffness, clamp slip and jacket wear on the actual cable.",
            fontsize=11,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    run()
