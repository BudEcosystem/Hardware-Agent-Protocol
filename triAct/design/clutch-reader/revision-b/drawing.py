"""Revision-specific shop callouts, paired high-stop inspection and finite-aperture transfer."""

from pathlib import Path
import numpy as np
from matplotlib import pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.backends.backend_pdf import PdfPages

P = Path(__file__).resolve().parent
m = np.load(P / "cad/fork.npz")
v = m["nominalv"]
f = m["nominalf"]
ink = "#203638"
teal = "#287c79"
ochre = "#a76a2b"
mist = "#ceebe4"


def figure(pg, title, subtitle):
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.060, 0.933, title, color=ink, fontsize=23, weight="bold")
    fig.text(0.062, 0.894, subtitle, color=teal, fontsize=10)
    fig.text(
        0.062,
        0.045,
        "TriAct   /   CR01B   /   17-4 PH H1150   /   mm   /   Finish against its paired cartridge",
        color=ink,
        fontsize=8,
    )
    fig.text(0.923, 0.045, f"{pg}/2", color=ink, fontsize=8)
    return fig


def proj(ax, a, b):
    ax.add_collection(
        PolyCollection(v[f][:, :, [a, b]], facecolors=teal, edgecolors="none")
    )
    ax.autoscale_view()
    ax.set_aspect("equal")
    ax.grid(alpha=0.22, lw=0.4)
    ax.tick_params(labelsize=7)


def txt(fig, x, y, t, sz=9.5):
    fig.text(x, y, t, ha="left", va="top", linespacing=1.42, fontsize=sz, color=ink)


def main():
    with PdfPages(P / "cad/CR01B-finish-and-gauges.pdf") as pdf:
        fig = figure(
            1,
            "CR01B  /  Matched solid selector fork",
            "One passive replacement   ·   Steel billet, finish ground working faces   ·   Other reader parts stay at revision A",
        )
        ax = fig.add_axes([0.069, 0.50, 0.42, 0.31])
        proj(ax, 0, 1)
        ax.set_title("Top view  ·  thumb stem to +X", fontsize=10)
        ax.set_xlabel("X")
        ax.set_ylabel("Y")
        ax = fig.add_axes([0.58, 0.48, 0.31, 0.34])
        proj(ax, 0, 2)
        ax.set_xlim(14.5, 18.85)
        ax.set_ylim(28.35, 34.55)
        ax.set_title("Vane end, viewed along Y", fontsize=10)
        ax.set_xlabel("X")
        ax.set_ylabel("Z")
        txt(
            fig,
            0.064,
            0.405,
            "Working arc\nR4.13–7.45, ±68° about +X, unchanged in plan.\nGrind the two bronze-facing lands to 1.760 ±0.005 thick.\nThe paired centre is Z32.080 + δ; the supplied nominal\nSTEP uses δ=+0.010. Accept only −0.300 ≤ δ ≤ +0.300.\nLeave 0.31 mm grind stock per axial face until matched.",
        )
        txt(
            fig,
            0.55,
            0.405,
            "Open optical notch\nCentre Z31.450, height 0.320 ±0.010, end at X16.34.\nKeep the Rev A finished vane at Y4.200, thickness\n0.340 ±0.015. Nominal leading face X14.705; finish to the\npaired head tops (sheet 2). Keep stem and cap datum.\nDeburr optical edges to ≤0.015 and gauge actual insertion.",
        )
        txt(
            fig,
            0.064,
            0.175,
            "Inspect the whole arc and runout at the working radius. Record the paired collar and fork IDs, δ, groove width, jaw thickness and optical edges.\nUse CR01B.step with the previous CR01 drawing for other unchanged dimensions. The two electronic boards, wire lands, deck and bracket retain their released datums.",
            9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = figure(
            2,
            "Match and receive the assembled cartridge",
            "High-idler axial reference   ·   Reject a part outside the bounded fit before powered duty",
        )
        ax = fig.add_axes([0.08, 0.60, 0.80, 0.17])
        ax.set_xlim(-0.08, 2.43)
        ax.set_ylim(-0.1, 1.18)
        ax.set_yticks([])
        for x0, x1, c in [
            (0, 0.295, mist),
            (0.295, 2.055, "#e3eceb"),
            (2.055, 2.35, mist),
        ]:
            ax.axvspan(x0, x1, color=c)
        ax.text(0.14, 0.52, "ENG\npossible", ha="center", va="center", fontsize=9)
        ax.text(
            1.175, 0.51, "Both paths blocked", ha="center", va="center", fontsize=10
        )
        ax.text(2.21, 0.52, "REL\npossible", ha="center", va="center", fontsize=9)
        ax.set_xticks([0, 0.295, 1.175, 2.055, 2.35])
        ax.set_xlabel("Shifter displacement from the gauged engaged hard stop (mm)")
        txt(
            fig,
            0.064,
            0.48,
            "Mechanical fixture\n1. Set high idler float; align all three dog phases. Indicate\n    first bottom at either non-working root.\n2. Lift the collar 0.120 ±0.005. Check full-depth axial\n    overlap ≥0.770 net of datum transfer/uncertainty.\n3. At the true ENG stop transfer the groove midplane to\n    CR01B. Finish the yoke to that centre within ±0.005.\n4. Verify both seated root gaps and released headroom.\n    Roll loaded collar 360°; reject if intervals conflict.",
        )
        txt(
            fig,
            0.55,
            0.48,
            "Optical and wear fixture\n1. Both heads: gauge actual insertion 0.880–0.910; skin\n    to floor ≥0.040. Reject pair with no common edge setting.\n2. Effective support ≤0.150 width; integrated endpoint\n    registration error ≤0.055; trace dark and permissive light.\n3. Minimum new running width 0.067; total shifter-to-\n    collar lost motion in service ≤0.110, including wear.\n4. Prove both ordered terminal codes, central dark state,\n    missing vane, wrong dog index and loaded return.",
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    main()
