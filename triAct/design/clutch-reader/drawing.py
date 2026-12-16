"""Inspection/finish sheets from released mesh coordinates, plus a true-size neutral deck drill template."""

from pathlib import Path
import sys
import numpy as np
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import PolyCollection
from matplotlib.patches import Circle
import ezdxf

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import geometry as g

M = np.load(P / "cad/native-meshes.npz")
ink = "#203335"
teal = "#397f81"
gold = "#b7833d"


def project(ax, k, a, b, color):
    v = M[k + "v"]
    f = M[k + "f"]
    ax.add_collection(
        PolyCollection(v[f][:, :, [a, b]], facecolors=color, edgecolors="none")
    )
    ax.autoscale_view()
    ax.set_aspect("equal")
    ax.tick_params(labelsize=7)
    ax.grid(lw=0.25, alpha=0.4)


def page(title, sub):
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.064, 0.943, title, fontsize=23, color=ink, weight="bold")
    fig.text(0.065, 0.898, sub, fontsize=10.2, color=teal)
    return fig


def text(fig, x, y, s, sz=10):
    fig.text(x, y, s, ha="left", va="top", fontsize=sz, color=ink, linespacing=1.40)


def finish(fig, pdf, pg):
    fig.text(
        0.065,
        0.038,
        "TriAct  •  Common rotary cartridge   |   mm   |   PDF views scaled to fit   |   +Z points toward handwheel",
        fontsize=8,
        color=ink,
    )
    fig.text(0.90, 0.038, f"{pg} / 3", fontsize=8, color=ink)
    pdf.savefig(fig)
    plt.close(fig)


def draw():
    with PdfPages(P / "cad/Clutch-reader-first-article.pdf") as pdf:
        fig = page(
            "CR01  /  Coded selector fork",
            "One piece per fitted cartridge   ·   17-4 PH H1150 stainless   ·   Reference assembly coordinate system",
        )
        ax = fig.add_axes([0.07, 0.47, 0.49, 0.34])
        project(ax, "CR01", 0, 1, teal)
        ax.set_xlabel("X")
        ax.set_ylabel("Y")
        ax.set_title("Plan, thumb stem toward +X", fontsize=11)
        ax = fig.add_axes([0.64, 0.47, 0.28, 0.34])
        project(ax, "CR01", 0, 2, teal)
        ax.set_xlim(14.25, 19.0)
        ax.set_ylim(28.1, 34.85)
        ax.set_xlabel("X")
        ax.set_ylabel("Z")
        ax.set_title("Coded blade enlargement", fontsize=11)
        text(
            fig,
            0.068,
            0.398,
            "Machined shift fork\nRetain all original bearing lands, jaw arc, cap seat and M1.2×0.25 tongue\nfrom the service-spindle S03 drawing. Use the complete CR01 STEP to\nreplace S03. Leave the added web integral. Deburr and passivate.\nWeb X17.76–18.60, Y1.12–4.32, Z31.65–32.65.",
            10,
        )
        text(
            fig,
            0.615,
            0.398,
            "Vane inspection\nX14.86–18.60, Z28.60–34.32. Y4.20 ±0.025.\nThickness 0.340 ±0.015; flatness ≤0.025.\nEDM the open notch to X16.34 ±0.025,\ncentre Z31.450 ±0.015, height 0.240 ±0.015.\nNo burr over 0.015 on optical edges.",
            10,
        )
        text(
            fig,
            0.068,
            0.19,
            "Use a wire-EDM or qualified thin-slot operation after finish machining. A bright polished burr can scatter light.\nCheck the passivated vane in both directions with production heads. The joined solver surfaces represent a single billet.",
            9,
        )
        finish(fig, pdf, 1)
        fig = page(
            "CR02  /  Removable pickup bracket",
            "One piece per fitted cartridge   ·   6061-T6 aluminium   ·   Inspect end datum after anodizing or finishing",
        )
        ax = fig.add_axes([0.07, 0.43, 0.36, 0.39])
        project(ax, "CR02", 0, 2, teal)
        ax.set_title("Side elevation", fontsize=11)
        ax.set_xlabel("X")
        ax.set_ylabel("Z")
        ax = fig.add_axes([0.52, 0.43, 0.36, 0.39])
        project(ax, "CR02", 1, 2, teal)
        ax.set_title("PCB face, viewed from +X", fontsize=11)
        ax.set_xlabel("Y")
        ax.set_ylabel("Z")
        for y, z in g.HEAD_HOLES:
            ax.add_patch(Circle((y, z), 0.825, fill=False, color="white", lw=1))
            ax.plot(y, z, "+", color="white", ms=4)
        text(
            fig,
            0.068,
            0.37,
            "Mounting datums\nFoot underside Z21.35, top Z23.82. Two Ø2.40 bearing\npads at X13.20 establish the board back face. Keep the\ncentre back face at X12.75, clear of mask, solder and wires.\nFace coplanarity ≤0.025. TAP 2× M1.6×0.35 through from\n+X at Y8.60, Z29.35 / 35.00. Indicate screw position ±0.04.",
            10,
        )
        text(
            fig,
            0.55,
            0.37,
            "Deck attachment\n2× M1.6×0.35 through along Z at X14.70, Y4.40 / 9.65.\nInspect alignment of bosses/feet after tapping. Gauge the\nfull thread and clean swarf. Model tap cylinders show space\nat the major diameter. Use a sacrificial deck to establish\nscrew preload and the allowed permanent set.",
            10,
        )
        finish(fig, pdf, 2)
        fig = page(
            "E03  /  Deck finish and receiving checks",
            "Additional holes only   ·   Retain all existing deck, lower bearing and tower datums   ·   See full-size DXF",
        )
        ax = fig.add_axes([0.075, 0.32, 0.42, 0.48])
        ax.set_aspect("equal")
        ax.set_xlim(-25, 26)
        ax.set_ylim(-21, 24)
        ax.set_xlabel("X")
        ax.set_ylabel("Y")
        ax.grid(lw=0.35, alpha=0.4)
        for xy in ((0, 0), (-15.5, 0)):
            ax.plot(*xy, "+", ms=11, color=ink)
        ax.add_patch(Circle((0, 0), 9, fill=False, color=ink, lw=1))
        for x, y in g.FOOT_HOLES:
            for r, col in ((0.86, teal), (1.51, gold)):
                ax.add_patch(Circle((x, y), r, fill=False, color=col, lw=1.3))
        ax.set_title("Top view; countersink from opposite face", fontsize=10)
        text(
            fig,
            0.56,
            0.79,
            "Drill Ø1.72 +0.04/0 through, 2 places.\nFrom the underside, apply a 90° countersink to accept\na flush Ø3.00 maximum head. Nominal Ø3.02 at Z19.55.\nX14.70 at both centres, Y4.40 / 9.65. Fixture and indicate\nto spindle bore, positive X toward thumb stem. Check the\nunderside is clear and both screw heads sit flush or below.",
            10,
        )
        text(
            fig,
            0.56,
            0.55,
            "One-reader bill\nCR01 replaces the existing fork. Add CR02, 2× M1.6×3\nslotted cheese heads and 2× M1.6×4 90° flat heads.\nFit one 0.80 mm head PCB with two Sharp GP1S396HCPSF\nand the five leads to its matching controller revision.\nThe electrical/PCB order includes both sensors.",
            10,
        )
        text(
            fig,
            0.07,
            0.24,
            "Qualify brightness, dark current, edge registration and raw-state behavior using the finished cartridge. A switch indication cannot establish transmitted\ntorque, dog overlap under load, or an intact fork after impact. Operate the clutch with drive isolated. Inspect and rerun all registration checks after service.",
            9,
        )
        finish(fig, pdf, 3)
    doc = ezdxf.new("R2010")
    doc.units = 4
    s = doc.modelspace()
    for n, c in (("REFERENCE", 8), ("DRILL", 4), ("UNDERSIDE_90DEG", 2)):
        doc.layers.new(n, dxfattribs={"color": c})

    def circle(pt, r, layer):
        s.add_circle(pt, r, dxfattribs={"layer": layer})

    circle((0, 0), 9, "REFERENCE")
    for x, y in g.FOOT_HOLES:
        circle((x, y), 0.86, "DRILL")
        circle((x, y), 1.51, "UNDERSIDE_90DEG")
    for x, y in ((-15.50, 0), (0, 0), *g.FOOT_HOLES):
        for a, b in (((x - 1.6, y), (x + 1.6, y)), ((x, y - 1.6), (x, y + 1.6))):
            s.add_line(a, b, dxfattribs={"layer": "REFERENCE"})
    for a, b in (
        ((-10, -15), (10, -15)),
        ((-10, -16), (-10, -14)),
        ((10, -16), (10, -14)),
    ):
        s.add_line(a, b, dxfattribs={"layer": "REFERENCE"})
    for pt, txt in (
        ((-10, -18), "20 mm check bar"),
        (
            (-17, -22),
            "TOP VIEW +Z; drill through from free deck, countersink from below.",
        ),
    ):
        s.add_text(
            txt, dxfattribs={"layer": "REFERENCE", "height": 0.85}
        ).set_placement(pt)
    path = P / "cad/E03-reader-drill.dxf"
    doc.saveas(path)
    assert len(ezdxf.readfile(path).modelspace().query('CIRCLE[layer=="DRILL"]')) == 2


if __name__ == "__main__":
    draw()
