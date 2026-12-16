"""Two workshop sheets and the inert glass reference artwork. Millimetres in the solid files."""

from pathlib import Path
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import PolyCollection
from matplotlib.patches import Rectangle

from gauge import tooling

P = Path(__file__).resolve().parent
ink = "#18343a"
green = "#147269"
grey = "#64787d"


def start(title, subtitle):
    fig = plt.figure(figsize=(11.7, 8.3), facecolor="white")
    fig.text(0.055, 0.934, title, fontsize=23, fontweight="bold", color=ink)
    fig.text(0.056, 0.890, subtitle, fontsize=11, color=grey)
    return fig


def text(fig, x, y, header, body):
    fig.text(x, y, header, fontsize=11, fontweight="bold", color=green, va="top")
    fig.text(x, y - 0.03, body, fontsize=9.3, color=ink, va="top", linespacing=1.48)


def projected(ax, solids):
    polys = []
    colors = []
    depth = []
    eye = np.array([0.55, -0.84, 0.55])
    eye = eye / np.linalg.norm(eye)
    right = np.cross([0, 0, 1], eye)
    right = right / np.linalg.norm(right)
    up = np.cross(eye, right)
    for solid, color in solids:
        verts, indices = solid.tessellate(0.04, 0.09)
        v = np.array([p.toTuple() for p in verts])
        f = np.asarray(indices)
        w = v[f]
        normal = np.cross(w[:, 1] - w[:, 0], w[:, 2] - w[:, 0])
        normal /= np.maximum(1e-10, np.linalg.norm(normal, axis=1))[:, None]
        rgb = np.asarray(matplotlib.colors.to_rgb(color))
        for a, n in zip(w, normal):
            if n @ eye < -0.01:
                continue
            polys.append(np.stack([a @ right, a @ up], axis=1))
            depth.append(a.mean(0) @ eye)
            colors.append(
                rgb * (0.57 + 0.43 * max(0, n @ np.array([-0.20, -0.48, 0.85])))
            )
    ix = np.argsort(depth)
    col = PolyCollection(
        [polys[i] for i in ix],
        facecolors=[colors[i] for i in ix],
        edgecolor="face",
        linewidth=0.16,
    )
    ax.add_collection(col)
    ax.autoscale()
    ax.set_aspect("equal")
    ax.axis("off")


def draw():
    t = tooling()
    with PdfPages(P / "review/Survey-tool.pdf") as pdf:
        f = start(
            "Transfer-dock support survey tool",
            "Temporary first-article tooling  /  nominal millimetres  /  use the STEP geometry for machining",
        )
        ax = f.add_axes([0.045, 0.41, 0.53, 0.44])
        projected(
            ax,
            [
                (t["SG01-fork"], green),
                (t["SG02-ground-pin"].translate((0, 0, 4)), "#bd8c43"),
                (t["M2-washer"].translate((0, 0, -2)), grey),
                (t["M2x4-screw"].translate((0, 0, -5)), grey),
            ],
        )
        f.text(
            0.076,
            0.41,
            "Exploded gauge, retained mandrel and M2 screw",
            fontsize=9.5,
            color=grey,
        )
        text(
            f,
            0.57,
            0.815,
            "SG01  |  Symmetric steel fork",
            "25.8 overall length × 9.6 width × 13.2 height.\nEar thickness 3.0. Clear throat 7.20 ±0.04.\nLine-ream both ears Ø4.025–4.045 in one setup.\nCoaxiality 0.02 to the lower datum bore.\nRear #10-32 UNF-2B through 9 mm web.\nFace and bore the force line through the mandrel\naxis, within 0.05 mm of the throat mid-plane.",
        )
        text(
            f,
            0.57,
            0.515,
            "SG02  |  Ground shoulder pin",
            "Journal Ø3.990–3.995 × 13.35 mm. Head\nØ6.50 × 1.60. Underside tapped M2×0.4,\n≥3.50 usable thread, 4.50 mm drill depth.\nBreak edges ≤0.10; polish journal Ra ≤0.4 µm.",
        )
        text(
            f,
            0.06,
            0.337,
            "Retention",
            "Use one M2×4 socket-head screw and one\nØ5.5/2.2 × 0.50 washer. Seat against the pin.\nLeave 0.15 mm nominal axial float to the fork.\nCheck retention and free movement by hand.",
        )
        text(
            f,
            0.57,
            0.337,
            "SG03  |  Bench master",
            "Two Ø4.5 through-holes at (22, ±10) for M4\nfixture bolts. The straight Ø4.030 nominal bore\nspans Z−1.875 to +1.875. Gauge and record bore,\nlead-in and fixture movement on the reference bench.",
        )
        f.text(
            0.06,
            0.113,
            "Material proposal: machined 4140 or equivalent steel for fork and master. Ground, suitably hardened steel for SG02.",
            fontsize=9.5,
            color=ink,
        )
        f.text(
            0.06,
            0.072,
            "Source: dry assembly, FD10 journal. Threads use tap-drill/major-diameter conventions. Gauge commercial fasteners and force-gauge thread.",
            fontsize=8.5,
            color=grey,
        )
        pdf.savefig(f)
        plt.close(f)
        f = start(
            "Measurement layout",
            "Remove the stationary docking head for the receiver test. Keep tooling and measuring stands out of all operating poses.",
        )
        ax = f.add_axes([0.07, 0.43, 0.46, 0.40])
        ax.set_aspect("equal")
        ax.axis("off")
        ax.set_xlim(-43, 43)
        ax.set_ylim(-19, 19)
        ax.add_patch(Rectangle((-37.5, -12.5), 75, 25, fc="#e6f2ed", ec=green, lw=1.5))
        for i, (sx, sy) in enumerate([(-1, -1), (-1, 1), (1, -1), (1, 1)], 1):
            x, y = sx * 34.5, sy * 9.5
            ax.plot([x - 1, x + 1], [y, y], color=ink)
            ax.plot([x, x], [y - 1, y + 1], color=ink)
            ax.text(
                x - sx * 3, y - sy * 2, str(i), ha="center", va="center", fontsize=9
            )
        ax.annotate(
            "75",
            (-37.5, -15),
            (37.5, -15),
            arrowprops=dict(arrowstyle="<->", color=grey),
            ha="center",
            fontsize=9,
        )
        ax.text(
            0, 0, "inert 75 × 25 × 1 reference", ha="center", va="center", color=green
        )
        text(
            f,
            0.56,
            0.79,
            "Four registered marks",
            "XY offsets from slide centre (±34.5, ±9.5).\nMark order: (−,−), (−,+), (+,−), (+,+).\nRead X and Y relative to a traceable loader datum.\nInclude uncertainty in the etched locations, plate\nflatness, temperature, optics and registration.",
        )
        text(
            f,
            0.56,
            0.53,
            "Signed force axes",
            "Force extension axes at fork clockings 0°, −45°,\n−90° and +45°. Use push and pull on each.\nThe alternative −135° setup clips the stage.\nTest at 20 N only within the stand maker’s or\nresponsible technician’s independently qualified limit.",
        )
        text(
            f,
            0.06,
            0.34,
            "Receiver-only test",
            "Apply through the FD10 journal with the fork.\nBrace only the traced moving structural carrier.\nRead FD10 against that carrier directly; motion of\nthe test pin includes clearance. Remove the tool.",
        )
        text(
            f,
            0.56,
            0.34,
            "Whole-stack test",
            "Refit FD01 and lock. Apply the independently\nmeasured force to a verified rigid holder pickup.\nRead all four glass marks against the loader, and\nread bush minus actual pin centre in the same axes.",
        )
        f.text(
            0.06,
            0.105,
            "The reference carries no test force. Use the field worksheet for uncertainty, remount and return limits; record actual physical evidence.",
            color=ink,
            fontsize=9.5,
        )
        f.text(
            0.06,
            0.071,
            "XY indication and all instruments require direct line of sight or a separately qualified probe setup on the incoming stand.",
            color=grey,
            fontsize=8.5,
        )
        pdf.savefig(f)
        plt.close(f)
    marks = []
    for i, (x, y) in enumerate(
        [(-34.5, -9.5), (-34.5, 9.5), (34.5, -9.5), (34.5, 9.5)], 1
    ):
        inward = 1 if x < 0 else -1
        marks.append(
            f'<g id="M{i}" transform="translate({x} {y})"><path d="M-.55 0 H.55 M0 -.55 V.55" fill="none" stroke="black" stroke-width=".06"/>'
        )
        for k in range(i):
            marks.append(
                f'<circle cx="{inward * (1.15 + k * 0.32):.2f}" cy="0" r=".09"/>'
            )
        marks.append("</g>")
    (P / "cad/Reference-mark-artwork.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="75mm" height="25mm" viewBox="-37.5 -12.5 75 25"><title>Four-mark inert reference; centre frame Y positive up</title><g transform="scale(1,-1)">'
        + "".join(marks)
        + "</g></svg>\n"
    )


if __name__ == "__main__":
    draw()
