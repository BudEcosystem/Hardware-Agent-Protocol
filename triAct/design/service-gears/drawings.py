"""Dimensioned drawing set for the two custom parts and its catalog screw."""

from pathlib import Path
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle, Circle, Wedge
from tooth import PIN, IDLER

R = Path(__file__).resolve().parent / "review"
plt.rcParams.update({"font.family": "DejaVu Sans", "pdf.fonttype": 42})
blue = "#27495a"
dark = "#162e35"
gray = "#56717d"
steel = "#aebfc4"
bronze = "#c79553"


def page(title, num):
    f = plt.figure(figsize=(11.7, 8.27))
    f.text(0.06, 0.925, title, fontsize=22, color=dark, weight="bold")
    f.text(
        0.06,
        0.882,
        "TRIACT   /   ROTARY CARTRIDGE   /   DESIGN FOR QUOTATION",
        fontsize=9,
        color=gray,
    )
    f.text(
        0.06,
        0.04,
        "DIMENSIONS IN mm     •     THIRD-ANGLE VIEWS     •     DO NOT SCALE     •     EXPRESS LIMITS GOVERN",
        fontsize=8,
        color=gray,
    )
    f.text(
        0.94,
        0.04,
        f"SG  /  01     |     {num} OF 3",
        fontsize=8,
        ha="right",
        color=gray,
    )
    return f


def text(f, x, y, title, lines):
    f.text(x, y, title, fontsize=11, weight="bold", color=blue, va="top")
    f.text(x, y - 0.036, lines, fontsize=9.25, color=dark, va="top", linespacing=1.45)


def ax(f, pos, lim):
    a = f.add_axes(pos)
    a.set_aspect("equal")
    a.set_xlim(lim[:2])
    a.set_ylim(lim[2:])
    a.axis("off")
    return a


def vo(a, g, bore, mat):
    q = g.outline()
    a.fill(*q.T, color=mat, ec=dark, lw=0.55)
    a.add_patch(Circle((0, 0), bore, color="white", ec=dark, lw=0.7))
    a.add_patch(Circle((0, 0), g.r, fill=False, ec=gray, lw=0.6, ls="--"))


def arrow(a, xy, to, t, loc="center"):
    a.annotate(
        t,
        xy=xy,
        xytext=to,
        fontsize=8.0,
        color=dark,
        ha=loc,
        arrowprops={"arrowstyle": "->", "color": gray, "lw": 0.75},
    )


def dim(a, x0, x1, y, label):
    a.annotate(
        "",
        (x0, y),
        (x1, y),
        arrowprops={
            "arrowstyle": "<->",
            "color": blue,
            "lw": 0.8,
            "shrinkA": 0,
            "shrinkB": 0,
        },
    )
    a.text(
        (x0 + x1) / 2, y + 0.10, label, ha="center", va="bottom", fontsize=8, color=blue
    )


def center(a, extent):
    a.plot([-extent, extent], [0, 0], ":", color=gray, lw=0.55)
    a.plot([0, 0], [-extent, extent], ":", color=gray, lw=0.55)


with PdfPages(R / "gear-drawings.pdf") as pdf:
    f = page("17T motor pinion and integral split hub", 1)
    a = ax(f, [0.04, 0.43, 0.46, 0.40], (-6.8, 6.8, -5.7, 5.7))
    vo(a, PIN, 0.755, steel)
    a.add_patch(Circle((0, 0), 2.90, ec=dark, fill=False, lw=0.85))
    a.plot([-0.11, -0.11], [0.76, 2.90], color=dark, lw=0.7)
    a.plot([0.11, 0.11], [0.76, 2.90], color=dark, lw=0.7)
    a.plot([-3.6, 3.6], [1.65, 1.65], "-.", color=blue, lw=0.7)
    center(a, 5.05)
    arrow(a, (0, -0.755), (-3.8, -4.12), "A  •  Ø1.506–1.515")
    arrow(a, (2.53, 1.40), (3.5, 4.65), "Ø5.80 ±0.02")
    a.text(
        0,
        -5.48,
        "Axial projection from +Z; boss and slot shown through face",
        ha="center",
        color=gray,
        fontsize=8,
    )
    a = ax(f, [0.48, 0.49, 0.46, 0.32], (-7.0, 7.0, -3.4, 4.6))
    a.add_patch(Rectangle((-4.75, 0), 9.5, 2.8, fc=steel, ec=dark, lw=0.85))
    a.add_patch(Rectangle((-2.90, -2.25), 5.8, 2.25, fc=steel, ec=dark, lw=0.85))
    a.add_patch(Rectangle((-0.755, -2.25), 1.51, 5.05, fc="white", ec=gray, lw=0.65))
    a.plot([-2.9, 2.9], [-0.27, -0.27], ":", c=gray, lw=0.85)
    a.plot([-2.9, 2.9], [-0.02, -0.02], ":", c=gray, lw=0.85)
    a.text(
        0,
        3.36,
        "Ø9.500 +0 / −0.020   •   b = 2.800 ±0.020",
        ha="center",
        fontsize=9,
        color=blue,
    )
    arrow(a, (-2.9, -2.25), (-5.9, -2.85), "Z23.20", loc="left")
    arrow(a, (3.7, 0), (5.6, -1.15), "B / Z25.45")
    arrow(a, (3.7, 2.8), (5.65, 2.0), "Z28.25")
    text(
        f,
        0.06,
        0.425,
        "Blank, hole and integral flexure",
        "UNS S17400 / ASTM A564, H1150 pre-aged bar. Bore is datum A.\nGear-side shoulder Z25.45 is datum B. Hub length below B is\n2.250 ±0.020. Tooth face and B perpendicular to A within 0.015 TIR.\nFinish bore Ra ≤0.8 µm. Use the measured Ø1.49–1.50 motor shaft.\nOpen axial kerf 0.220 ±0.020 through the outer rim into the bore.\nCross relief Z25.18–25.43, 0.250 ±0.020 wide, ending at Y−0.15\n±0.05. Preserve the opposite half web. Deburr under magnification.",
    )
    text(
        f,
        0.52,
        0.425,
        "Clamp cross axis and purchased screw",
        "Axis +X at Y+1.650 ±0.020 and Z24.230 ±0.020. Spotface Ø2.40\n+0.04/0, seating plane X−1.550 ±0.025. Near jaw clearance Ø1.35\n+0.04/0. Far jaw M1.2 × 0.25–6H through. Tap before the slit.\nGauge 6H, clean, then check shaft seating and free-to-clamped slip.\nAccu SFE-M1.2-4-A2, DIN 84, 4 mm underhead, Ø2.30 × 0.80 max\nhead, 0.30 slot. The screw end may project through the free far side.\nUse a fine wire or slitting saw with verified kerf. Inspect both jaws.",
    )
    pdf.savefig(f)
    plt.close(f)
    f = page("45T bearing-bronze idler with three integral dogs", 2)
    a = ax(f, [0.04, 0.42, 0.47, 0.43], (-14.8, 14.8, -13.5, 13.5))
    vo(a, IDLER, 3.012, bronze)
    for d in (0, 120, 240):
        a.add_patch(
            Wedge(
                (0, 0),
                5.60,
                d + 0.5,
                d + 59.5,
                width=0.90,
                fc="#a96c30",
                ec=dark,
                lw=0.65,
            )
        )
    center(a, 12.4)
    arrow(a, (0, -3.012), (-6.9, -9.3), "A  •  Ø6.018–6.030")
    a.text(
        0,
        -13.0,
        "Dog face, looking from +Z; 0° points toward +X",
        ha="center",
        fontsize=8,
        color=gray,
    )
    a = ax(f, [0.50, 0.49, 0.44, 0.34], (-14.6, 14.6, -4.8, 7.8))
    a.add_patch(Rectangle((-11.7, 0), 23.4, 2.8, fc=bronze, ec=dark, lw=0.8))
    a.add_patch(Rectangle((-3.012, 0), 6.024, 2.8, fc="white", ec=gray, lw=0.7))
    for s in (-1, 1):
        a.add_patch(
            Rectangle(
                (4.7 if s == 1 else -5.6, 2.8),
                0.90,
                1.35,
                fc="#a96c30",
                ec=dark,
                lw=0.75,
            )
        )
    dim(a, -11.7, 11.7, -2.0, "Ø23.400 +0 / −0.020")
    arrow(a, (8, 0), (9.9, -4.0), "B / Z26.00")
    arrow(a, (8, 2.8), (10.7, 6.4), "Z28.80")
    arrow(a, (5.2, 4.15), (2.6, 6.0), "Z30.15")
    text(
        f,
        0.06,
        0.425,
        "Journal and thrust faces",
        "One piece, drawn from C54400 phosphor bronze / ASTM B139.\nBore Ø6.018–6.030 in the finished condition, Ra ≤0.8 µm,\ncylindricity ≤0.008. Mate with a Ø5.990–5.996 ground journal.\nBoth faces supply continuous thrust lands R3.05–4.50; local bore\nedge break 0.015 max to retain the annulus. Face width 2.800\n±0.015. Face runout to A ≤0.015, lands Ra ≤0.8 µm. Assemble\nwith separately sized thrust retention and measure 0.02–0.08 float.",
    )
    text(
        f,
        0.52,
        0.425,
        "Three integral castellations and phasing",
        "Dog inner R4.70 ±0.025, outer R5.60 ±0.025, height 1.350\n±0.025 above the top face. Three equal sectors at 120° spacing.\nEach starts 0.50° and ends 59.50° after its 120° index, ±0.25°.\nAngular datum = tooth centre at +X. Fixed dog wall to bore axis\nparallel within 0.015 over full height. Break free edges ≤0.05.\nLocal face-to-dog root R0.05 max; keep shoulders clear of the\nsliding collar. Verify full disengagement and both drive directions.",
    )
    pdf.savefig(f)
    plt.close(f)
    f = page("Tooth definition, meshing and acceptance", 3)
    a = f.add_axes([0.06, 0.52, 0.88, 0.29])
    a.axis("off")
    rows = [
        ["Teeth / profile-shift coefficient", "17  /  +0.020", "45  /  −0.020"],
        ["Reference Ø  /  finished tip Ø", "8.500  /  9.500", "22.500  /  23.400"],
        ["Finished root Ø ±0.020", "7.270", "21.230"],
        [
            "Reference circular tooth thickness ±0.010",
            f"{PIN.thickness():.4f}",
            f"{IDLER.thickness():.4f}",
        ],
        [
            "Span micrometer, number of teeth",
            f"{PIN.span(2):.4f} ±0.0094 over 2",
            f"{IDLER.span(6):.4f} ±0.0094 over 6",
        ],
        [
            "Finished active flank deviation / runout",
            "±0.005 / ≤0.014 TIR",
            "±0.005 / ≤0.014 TIR",
        ],
    ]
    tab = a.table(
        cellText=rows,
        colLabels=["Drawing characteristic", "17T pinion", "45T idler"],
        cellLoc="left",
        colLoc="left",
        colWidths=[0.45, 0.275, 0.275],
        bbox=[0, 0, 1, 1],
    )
    tab.auto_set_font_size(False)
    tab.set_fontsize(9)
    for (i, j), c in tab.get_celld().items():
        c.set_edgecolor("#d9e1e0")
        c.set_facecolor("#e2e9e7" if i == 0 else "white")
    text(
        f,
        0.06,
        0.46,
        "Machining definition",
        "Module 0.500, pressure angle 20°, straight spur, helix 0°.\nUse the generated rack fillet from the solid or the matching DXF.\nGenerating tool tip R0.190, dedendum 1.25m. Each finished tooth\nis thinned by 0.050 on its reference circle. The 45T OD is capped\nat 23.400 to keep 17T entry above the involute transition.\nDo not fit sharp straight extensions below the base circle.\nFlank finish Ra ≤1.6 µm. General nonfunctional ±0.05 / ±0.5°.\nBore and working surfaces control the inspection reference.",
    )
    text(
        f,
        0.52,
        0.46,
        "Batch inspection and installed conditions",
        "Set the measured fixture centre to 15.500 ±0.020. Check TIR\non mandrels, record tooth thickness around each wheel, measure\nflank profile and root transition, and compare composite rolling\nerror with the actual mating gear. At 15.500, transverse lash target\n0.100 mm, drawing stack 0.059–0.141. Measure a whole hunting\ncycle in both directions. Establish real transmitted torque, axial\npull-off, wear, lubricant compatibility and thermal margin on the\ncomplete pod. Evaluation units carry no load rating.",
    )
    pdf.savefig(f)
    plt.close(f)
