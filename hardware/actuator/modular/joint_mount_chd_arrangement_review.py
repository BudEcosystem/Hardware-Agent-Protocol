"""Render the cross-layout torque screen and six-joint engineering review."""

import csv
import json
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from PIL import Image

from joint_mount_chd_arrangement_screen import DEST


def read(name):
    return json.loads((DEST / name).read_bytes())


def page(title, sub):
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(0.055, 0.928, title, fontsize=20, color="#193e46", weight="bold")
    fig.text(0.055, 0.875, sub, fontsize=11)
    return fig


def build():
    data = read("arrangements.json")
    healthy = read("six-axis-mcp.json")
    cad = read("cad-readback.json")
    assert (
        healthy["healthy"]["assembly"]
        == cad["assembly"]
        == data["six-axis"]["assembly"]
    )
    with (DEST / "comparison.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "layout",
                "axes",
                "kg",
                "sampled",
                "clear",
                "max_upright_nm",
                "max_wall_nm",
                "max_any_nm",
                "best_mount_lower_nm",
                "best_mount_attained_nm",
                "first_tilt_deg",
                "upright_above_28",
                "upright_above_58",
                "max_free_tip_mm_at_10_n",
            ]
        )
        for name, r in data.items():
            w.writerow(
                [
                    name,
                    r["axes"],
                    r["body_mass_kg"],
                    r["sampled"],
                    r["clear"],
                    *[r["worst"][k]["demand_nm"] for k in ("upright", "wall", "any")],
                    r["mount_minimax"]["lower_nm"],
                    r["mount_minimax"]["attained_nm"],
                    r["first_tilt_deg"],
                    r["above_drive_cap"]["upright"],
                    r["above_rated_upright"],
                    r["worst"]["deflection"]["mm"],
                ]
            )
    with PdfPages(DEST / "arrangement-review.pdf") as pdf:
        fig = page(
            "Six CHD joints in the indexed arm",
            "Six identical rotary joints and five indexed elbows at the reference approach pose. The structure ends at the terminal mating face.",
        )
        for i, (file, label) in enumerate(
            (
                ("six-chd-arm.png", "Assembled at approach"),
                ("six-chd-exploded.png", "Exploded at ten seams"),
            )
        ):
            ax = fig.add_axes([0.03 + i * 0.49, 0.32, 0.47, 0.48])
            ax.imshow(Image.open(DEST / file))
            ax.axis("off")
            ax.set_title(label, fontsize=12)
        fig.text(
            0.055,
            0.28,
            f"{cad['bom_pieces']} structural pieces   /   {cad['solids']} verified STEP solids   /   Four screws and washers per seam",
            fontsize=13,
            weight="bold",
        )
        fig.text(
            0.055,
            0.19,
            f"The HMS/MCP bridge completed the approach and a 2 mm Cartesian probe. Final rigid-model error was {healthy['healthy']['position_error_mm']:.4f} mm.",
            fontsize=11,
        )
        fig.text(
            0.055,
            0.13,
            "A subsequent high-load request was refused during preflight with no change to the observed pose.",
            fontsize=11,
        )
        fig.text(
            0.055,
            0.06,
            "The payload is represented by mass in the dynamics model. Tooling, installation anchors and cabling require an installation design.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Torque and deflection depend on the arrangement",
            "Each source layout uses the same CHD joint. Loads include gravity and up to 10 N in any direction at the configured work point.",
        )
        ax = fig.add_axes([0.16, 0.24, 0.39, 0.52])
        ay = fig.add_axes([0.65, 0.24, 0.28, 0.52])
        names = list(data)
        y = np.arange(len(names))
        ax.barh(
            y - 0.18,
            [v["worst"]["upright"]["demand_nm"] for v in data.values()],
            0.33,
            label="Upright base",
            color="#236775",
        )
        ax.barh(
            y + 0.18,
            [v["worst"]["wall"]["demand_nm"] for v in data.values()],
            0.33,
            label="Wall, worst azimuth",
            color="#c8824d",
        )
        ax.axvline(28, ls="--", lw=1, color="#456")
        ax.axvline(58, ls=":", lw=1, color="#456")
        ax.set(yticks=y, yticklabels=names, xlabel="Peak static shaft demand (N·m)")
        ax.invert_yaxis()
        ax.legend(loc="lower center", bbox_to_anchor=(0.47, -0.29), ncol=2, fontsize=8)
        defs = [v["worst"]["deflection"]["mm"] for v in data.values()]
        ay.barh(y, defs, color="#377784")
        ay.set(yticks=y, yticklabels=[], xlabel="Free tip deflection at 10 N (mm)")
        ay.invert_yaxis()
        for i, v in enumerate(defs):
            ay.text(v + 0.015, i, f"{v:.3f}", va="center", fontsize=8)
        ay.set_xlim(0, max(defs) * 1.24)
        fig.text(
            0.055,
            0.09,
            "Dashed and dotted lines show the 28 N·m modeled drive cap and 58 N·m catalog rating, respectively. Deflections use assumed joint stiffness.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        six = data["six-axis"]
        m = six["mount_minimax"]
        fig = page(
            "Where the six-axis arrangement can work",
            "1,024 Sobol joint vectors, home and all joint-limit corners. Only endpoints clearing the mount plane and other modules enter the load screen.",
        )
        vals = [
            six["clear"] - six["above_drive_cap"]["upright"],
            six["above_drive_cap"]["upright"] - six["above_rated_upright"],
            six["above_rated_upright"],
        ]
        ax = fig.add_axes([0.09, 0.39, 0.42, 0.34])
        ax.bar(
            ["≤28 N·m", "28–58 N·m", ">58 N·m"],
            vals,
            color=["#236775", "#b8844f", "#a55246"],
        )
        ax.set_ylabel("Clear upright configurations")
        ax.set_ylim(0, max(vals) * 1.18)
        for i, v in enumerate(vals):
            ax.text(i, v + 10, str(v), ha="center")
        fig.text(
            0.58,
            0.65,
            f"{m['lower_nm']:.2f}–{m['attained_nm']:.2f} N·m",
            size=21,
            color="#193e46",
            weight="bold",
        )
        fig.text(0.58, 0.58, "Best possible peak across base orientations", size=11)
        fig.text(0.58, 0.52, "for these sampled poses and load cases.", size=11)
        fig.text(
            0.055,
            0.25,
            f"The lowest sampled-direction peak exceeds the 58 N·m rating even after a conservative {m['attained_nm'] - m['lower_nm']:.2f} N·m orientation-grid allowance.",
            size=11,
        )
        fig.text(
            0.055,
            0.18,
            "The short approach/probe duty succeeded at fixed upright mounting. Whole-range use requires a changed load envelope or mechanism.",
            size=11,
        )
        size25 = read("catalog-mass-screen.json")["sizes"]["25"]["largest"]
        fig.text(
            0.055,
            0.125,
            f"With size-25 drive masses the sampled demand rises to {size25['upright']['torque_nm']:.1f} N·m upright and {size25['any']['torque_nm']:.1f} N·m worst. The 25-100 is rated 126 N·m.",
            size=11,
        )
        fig.text(
            0.055,
            0.065,
            "Calculation assumes nominal CAD mass distribution, a rigid mount and the stated payload. The bearing, holding brake and physical tracking remain unqualified.",
            size=9,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    build()
