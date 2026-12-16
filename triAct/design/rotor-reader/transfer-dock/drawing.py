"""Two printable datum and contact sheets derived from the actual stored CAD tessellations."""

from pathlib import Path
import json
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.backends.backend_pdf import PdfPages
from scipy.spatial import ConvexHull

P = Path(__file__).resolve().parent


def common(ax, title):
    ax.set_aspect("equal")
    ax.grid(alpha=0.13)
    ax.set_title(title, loc="left", fontweight="bold", fontsize=12, color="#163935")
    ax.tick_params(labelsize=8)


def trace(ax, v, tri, a, b, col):
    ed = np.unique(
        np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [0, 2]], tri[:, [1, 2]]]), axis=1), axis=0
    )
    u = v[:, [a, b]]
    # Draw the true outer silhouette and faint tessellation from exact solids.
    h = ConvexHull(u)
    key = np.r_[h.vertices, h.vertices[0]]
    ax.plot(u[key, 0], u[key, 1], color=col, lw=0.7)
    ax.add_collection(
        LineCollection(u[ed[:: max(1, len(ed) // 170)]], colors=col, lw=0.22, alpha=0.13)
    )
    ax.autoscale_view()


def page(pdf, title, sub, rows, notes):
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.066, 0.932, title, fontsize=23, weight="bold", color="#183B38")
    fig.text(0.068, 0.891, sub, fontsize=10, color="#41625F")
    for n, (label, obj, axes) in enumerate(rows):
        ax = fig.add_axes([0.07 + n * 0.47, 0.345, 0.405, 0.482])
        common(ax, label)
        for vs, fs, col in obj:
            trace(ax, vs, fs, *axes, col)
        ax.set_xlabel("World " + ["X", "Y", "Z"][axes[0]] + " (mm)")
        ax.set_ylabel("World " + ["X", "Y", "Z"][axes[1]] + " (mm)")
    for j, line in enumerate(notes):
        fig.text(0.068, 0.25 - j * 0.039, line, fontsize=10, color="#244844")
    fig.text(
        0.07,
        0.026,
        "TRIACT  /  First article  /  millimetres  /  fit and physical commissioning required",
        fontsize=8,
        color="#596967",
    )
    pdf.savefig(fig)
    plt.close(fig)


def main():
    m = np.load(P / "cad/dock.npz")
    parts = json.loads((P / "cad/docks.json").read_text())
    c = np.load(P / "cad/contact.npz")
    cs = json.loads((P / "cad/contact-index.json").read_text())
    palette = {
        "stationary": "#778785",
        "receiver": "#2e6871",
        "driver": "#8f6835",
        "traveler": "#ba642f",
        "contact": "#bd921f",
    }

    def members(prefixes, down=False):
        import copy

        out = []
        for i, r in parts.items():
            if not r["name"].startswith(prefixes):
                continue
            v = m[i + "v"].copy()
            g = r["group"]
            if down and g in ("traveler", "driver", "contact"):
                v[:, 2] -= 7.45 if g == "contact" else 8.0
            if down and g == "receiver":
                v += np.array([0.30, 0.23, 0])
            out.append((v, m[i + "f"], palette[g]))
        return out

    def spring(group):
        return [
            (c[i + "freev"], c[i + "freef"], "#ae692d" if "leaf" in n else "#376a64")
            for i, n in cs.items()
            if n.startswith(group)
        ]

    with PdfPages(P / "review/Dock-interface.pdf") as pdf:
        page(
            pdf,
            "Transfer dock",
            "The fixed motor frame clamps the stage. A separate receiver follows both moving coordinates.",
            [
                ("Receiver and Ø4 locator, top", members(("FD09", "FD10", "FD11")), (0, 1)),
                (
                    "Actuator and actual proof contacts, engaged",
                    members(
                        (
                            "FD01",
                            "FD03",
                            "FD04",
                            "FD05",
                            "FD06",
                            "FD07",
                            "FD08",
                            "FD10",
                            "FD11",
                            "FD12",
                            "FD13",
                            "FD14",
                        ),
                        True,
                    ),
                    (0, 2),
                ),
            ],
            [
                "Fixed pin axis X −89.00, Y +19.80. Set the matched receiver from the measured transfer alignment.",
                "Ground pin Ø3.995–4.000. Finished bush Ø4.025–4.040. Lead-in Ø6.04 over 1.20. Match and gauge.",
                "Retracted tip Z 166.35. Engaged tip Z 158.35. Nominal full-diameter straight overlap 2.70.",
                "M2.5 × 0.35 single start, matched bronze nut. D3 motor socket and external thrust capture.",
                "Do not clamp a decorative scale. Qualify the structural carriage, travel limits and retained load.",
            ],
        )
        page(
            pdf,
            "Compliant loader fingers",
            "Replace both old elastomer pads and machine matched pockets in the original fingers and carrier.",
            [
                ("One opposed shoe, top", spring("far /"), (0, 1)),
                ("Longitudinal sprung heel, side", spring("heel /"), (0, 2)),
            ],
            [
                "FD21 ×2. Two 301 leaves per shoe, 0.075 × 1.20, active length 8.30. Free face at Y = −32 ±12.02.",
                "Two M1 threaded seats per shoe at X −42.30 and −40.52, Z 156.0. Finish the active pocket to R 14.37.",
                "FD22. Two 301 leaves, 0.050 × 2.00, active length 7.80. Free heel face X −36.90, center Y −32.00.",
                "One M1.4 screw at X −56.50, Y −32.00 anchors to the cantilever. Deburr the adjacent guide pockets.",
                "Spring temper, clamps/welds, adhesive, edge friction and actual slide variation require first-article proof.",
            ],
        )


if __name__ == "__main__":
    main()
