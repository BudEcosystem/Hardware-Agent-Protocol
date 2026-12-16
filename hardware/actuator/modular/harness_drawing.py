"""Dimensioned carrier sections and fixed rack anchor coordinates."""

import argparse
import json

import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

from camera_wrist_drawing import section
from harness_cad import DEST, POST


def main(rack="a"):
    out = DEST if rack == "a" else DEST / f"rack-{rack}"
    head = cq.importers.importStep(str(DEST / "carrier.step")).val()
    deck = cq.importers.importStep(str(DEST / "stator-carrier.step")).val()
    conf = json.loads((out / "installation.json").read_text())
    with PdfPages(str(out / "installation.pdf")) as pdf:
        fig, ax = plt.subplots(1, 2, figsize=(11.7, 8.3))
        fig.subplots_adjust(top=0.86, bottom=0.23, wspace=0.32)
        fig.suptitle("TA90-A   /   Twin M23 stator support", fontsize=19)
        section(
            ax[0],
            deck,
            cq.Face.makePlane(500, 500, (0, 130, 26), (0, 0, 1)),
            (0, 1),
            "#15586c",
        )
        for x in (-POST, POST):
            ax[0].add_patch(plt.Circle((x, POST), 6, fill=False, color="#c56e23"))
        ax[0].set(
            title="Deck section at Z = 26",
            xlabel="Stator X (mm)",
            ylabel="Stator Y (mm)",
            xlim=(-68, 68),
            ylim=(30, 235),
        )
        section(
            ax[1],
            head,
            cq.Face.makePlane(500, 500, (-20, 130, 48), (1, 0, 0)),
            (1, 2),
            "#15586c",
        )
        section(
            ax[1],
            cq.importers.importStep(str(DEST / "motor-boot.step")).val(),
            cq.Face.makePlane(500, 500, (-20, 150, 48), (1, 0, 0)),
            (1, 2),
            "#b56724",
        )
        for y in (80, 140, 200, 224, 344):
            ax[1].axvline(y, lw=0.65, color="#999999", ls=":")
        ax[1].set(
            title="Motor channel at X = −20",
            xlabel="Stator Y (mm)",
            ylabel="Stator Z (mm)",
            xlim=(40, 350),
            ylim=(12, 84),
        )
        for a in ax:
            a.set_aspect("equal")
            a.grid(alpha=0.17)
        fig.text(
            0.08,
            0.16,
            "Paired post centers (±48.083, 48.083). Clamp on Ø12 posts, Z24–34. Connector axes at X = ±20, Z = 48.",
            fontsize=10,
        )
        fig.text(
            0.08,
            0.12,
            (
                "Shell station Y105–117. Jacket station Y212–224. Short sleeve ends at Y344. See sleeve section drawing for extended outlets."
                if rack in ("d", "e")
                else "Shell station Y105–117. Jacket station Y212–224. Boot ends at Y344 in its straight neutral form."
            ),
            fontsize=10,
        )
        fig.text(
            0.08,
            0.08,
            "A 0.5 mm split separates the clamp halves. The STEP models represent a nominal installed fit. Inspect actual shell and jacket OD.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig, ax = plt.subplots(1, 2, figsize=(11.7, 8.3))
        fig.subplots_adjust(top=0.87, bottom=0.18, wspace=0.2)
        fig.suptitle(
            f"{conf['revision']}   /   Fixed cable anchor coordinates", fontsize=18
        )
        for a, sign in zip(ax, (-1, 1)):
            for i, pair in enumerate(conf["anchors_mm"], 1):
                for k, (x, y, z) in enumerate(pair):
                    if y * sign < 0:
                        continue
                    a.plot(x, z, "o", color=("#b56724", "#15586c")[k])
                    a.annotate(
                        f"J{i}{('M', 'F')[k]}",
                        (x, z),
                        xytext=(4, 5),
                        textcoords="offset points",
                        fontsize=8,
                    )
            a.set(
                title=f"World Y = {sign * 644} mm",
                xlabel="World X (mm)",
                ylabel="World Z (mm)",
                xlim=(
                    min(
                        -170,
                        min(p[0] for pair in conf["anchors_mm"] for p in pair) - 35,
                    ),
                    480,
                ),
                ylim=(190, 1250),
                aspect="equal",
            )
            a.grid(alpha=0.2)
        fig.text(
            0.08,
            0.1,
            "Datum is the fixed mounting face at joint one. M = motor, F = feedback. The schedule gives XYZ and free span per lead.",
            fontsize=10,
        )
        fig.text(
            0.08,
            0.065,
            "Coordinates locate cable support points. Hole sizes, fastening hardware, cabinet tails and rack member sizing await the installed hardware.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rack", choices=("a", "b", "c", "d", "e"), default="a")
    main(parser.parse_args().rack)
