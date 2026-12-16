"""Prepare the dimensioned shop discussion sheet, derived from the two fitted stages."""

from pathlib import Path
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle
from layout import AXES, Drive, profiles

P = Path(__file__).resolve().parent


def page(heading, subtitle):
    f = plt.figure(figsize=(11.69, 8.27))
    f.text(0.055, 0.93, heading, fontsize=21, color="#172f35", weight="bold")
    f.text(0.055, 0.893, subtitle, fontsize=10, color="#495e60")
    f.text(
        0.055,
        0.035,
        "TRIACT     /     STAGE DRIVE FIRST ARTICLE     /     WORLD COORDINATES IN mm",
        fontsize=8,
        color="#526a6c",
    )
    return f


def note(f, x, y, text, size=10):
    f.text(x, y, text, fontsize=size, color="#203537", va="top", linespacing=1.55)


def main():
    destination = P / "cad/Stage-drive-dimensions.pdf"
    with PdfPages(destination) as pdf:
        f = page(
            "Two independent stage transmissions",
            "Plan view of each belt at its own height. The coordinate axes correspond to the saved workstation.",
        )
        for j, axis in enumerate(AXES):
            g = Drive(axis)
            a = f.add_axes([0.06 + j * 0.49, 0.30, 0.40, 0.51])
            out, inn, k, r = profiles(g)
            for poly, col in [
                (out, "#326754"),
                (inn, "#ffffff"),
                (k, "#759fa3"),
                (r, "#4c7781"),
            ]:
                v = g.world(poly)
                a.fill(v[:, 0], v[:, 1], color=col)
            a.add_patch(Circle(g.idler, 9.5, facecolor="#d7b37c", edgecolor="#715b42"))
            a.add_patch(Circle(g.idler, 3, facecolor="white", edgecolor="#715b42"))
            a.plot([g.o[0], g.d[0]], [g.o[1], g.d[1]], "--", lw=0.65, color="#304449")
            a.plot(*g.o, "+", color="#203537")
            a.plot(*g.d, "+", color="#203537")
            a.set_aspect("equal")
            a.set_xlabel("World X (mm)")
            a.set_ylabel("World Y (mm)")
            a.grid(alpha=0.15)
            a.spines[["top", "right"]].set_visible(False)
            a.set_title(
                axis + "   " + ("X translation" if axis == "AX03" else "Y translation"),
                loc="left",
                fontsize=13,
            )
            note(
                f,
                0.07 + j * 0.49,
                0.24,
                f"Knob (63, −21)    •    Remote {tuple(g.remote)}    •    Z{g.z:.0f}\nCentre distance {g.C:.3f}    •    Matched {g.teeth}T pair, 1:1\nBelt {g.loop}T × 2.5 = {g.L:.1f} pitch length, width 4.0\nNominal Ø19 idler ({g.idler[0]:.2f}, {g.idler[1]:.2f})",
                10,
            )
        pdf.savefig(f)
        plt.close(f)
        f = page(
            "Hub, shaft and take-up details",
            "Axial dimensions use the belt midplane as datum Z0. Verify the actual knob, shaft and stationary lips before machining.",
        )
        a = f.add_axes([0.065, 0.36, 0.47, 0.42])
        a.add_patch(Rectangle((-8, -19), 16, 16.6, facecolor="#7b9fa6"))
        a.add_patch(Rectangle((-12.475, -2.4), 24.95, 4.8, facecolor="#507984"))
        for z in [-3, 2.4]:
            a.add_patch(Rectangle((-14.1, z), 28.2, 0.6, facecolor="#50626b"))
        a.add_patch(Rectangle((-3, 2.4), 6, 9.32, facecolor="#7b9fa6"))
        for z in [5.8, 8.8]:
            for x in [-5, 3]:
                a.add_patch(
                    Rectangle((x, z), 2, 3, edgecolor="#31485a", facecolor="#bbbfc0")
                )
        a.axvline(0, color="#455c60", lw=0.65, ls="-.")
        a.axhline(0, color="#455c60", lw=0.65, ls="-.")
        a.set_xlim(-17, 17)
        a.set_ylim(-21, 16)
        a.set_aspect("equal")
        a.set_ylabel("Z relative to belt plane (mm)")
        a.set_xlabel("Shaft section (mm)")
        a.grid(alpha=0.15)
        note(
            f,
            0.54,
            0.82,
            "REMOTE ROTOR\nTurn from matching T2.5 toothed bar. Keep 4.80 ±0.05\nof tooth face. Cup stem Ø16.00 −0.03, 16.6 long.\nJournal Ø6.000 −0.005. Two MR106ZZ, 6 × 10 × 3.\nRetaining washer clamps inner races with 0.08 axial\nstand-down at shaft end. Set outer seat for slip fit.\nIndicate tooth OD and stem to ≤0.05 mm TIR.",
            9.5,
        )
        note(
            f,
            0.54,
            0.53,
            "FACTORY KNOB COLLAR\nStudy OD X20 / Y18. Re-bore from the actual ODs.\nSplit metal bore = measured peak OD +0.28. Nominal\n0.14 mm radial film. Ø22.55 / 20.90 grip necks.\nClock the 0.34 slit in a groove. External removable\ntwin M1.6 clamp and 4.60 wide collar above teeth.\nDemonstrate grip and finish protection on a gauge.",
            9.5,
        )
        note(
            f,
            0.067,
            0.26,
            "CLAMP AND TENSION\nEach C-jaw straddles the 11 mm modeled stage lip. Two soft-faced M3 screws preload an opposed pad.\nA 626-2Z backside roller takes up both belts at fixed shaft centres. The lower Y locking nut uses a 2.9 mm\nrecess. Remove or loosen the lower unit first when servicing X. Read belt tension and wheel torque directly.\nTool a coupon for M1.6 thread depth, washer seating and shaft alignment before the first pair is assembled.",
            9.5,
        )
        pdf.savefig(f)
        plt.close(f)


if __name__ == "__main__":
    main()
