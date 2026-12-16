"""Dimensioned manufacturing sheets from exact OpenCascade section edges."""

import math
from pathlib import Path
import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle
from parts import POSTS

P = Path(__file__).resolve().parent
CAD = P / "cad"
OUT = P / "review"
ink = "#17292d"
muted = "#46726f"
rule = "#bccac7"


def sec(ax, name, plane, origin=(0, 0, 0), color=ink):
    s = cq.importers.importStep(str(CAD / (name + ".step"))).val()
    section = cq.Workplane(plane, origin=origin).newObject([s]).section().val()
    for e in section.Edges():
        pp, _ = e.sample(max(2, round(e.Length() / 0.13)))
        ax.plot(
            [p.x for p in pp],
            [p.z if plane == "XZ" else p.y for p in pp],
            lw=0.85,
            color=color,
        )


def dim(ax, a, b, t, d=0.6):
    ax.annotate(
        "",
        xy=b,
        xytext=a,
        arrowprops=dict(arrowstyle="<->", color=muted, shrinkA=0, shrinkB=0, lw=0.75),
    )
    x = (a[0] + b[0]) / 2
    y = (a[1] + b[1]) / 2
    ax.text(
        x + (d if a[0] == b[0] else 0),
        y + (d if a[1] == b[1] else 0),
        t,
        color=muted,
        fontsize=8,
        rotation=90 if a[0] == b[0] else 0,
        ha="left" if a[0] == b[0] else "center",
        va="center" if a[0] == b[0] else "bottom",
        bbox=dict(boxstyle="square,pad=.04", facecolor="white", edgecolor="none"),
    )


def figure(title, sub, num):
    f = plt.figure(figsize=(11.69, 8.27))
    f.patch.set_facecolor("white")
    f.text(0.055, 0.936, title, fontsize=22, color=ink)
    f.text(0.057, 0.900, sub, fontsize=10, color=muted)
    f.text(
        0.057,
        0.038,
        "TRIACT   /   SERVICE CARTRIDGE     •     PROTOTYPE MACHINING DRAWING     •     millimetres     •     DO NOT SCALE",
        fontsize=9,
        color=muted,
    )
    f.text(0.913, 0.038, f"{num} / 4", fontsize=9, color=muted)
    return f


def panel(f, rect, xspan, yspan):
    a = f.add_axes(rect)
    a.set_aspect("equal")
    a.set_xlim(*xspan)
    a.set_ylim(*yspan)
    a.set_axis_off()
    return a


def block(f, x, y, title, lines, space=0.030):
    f.text(x, y, title, fontsize=12, color=ink, weight="bold")
    for i, line in enumerate(lines):
        f.text(x, y - 0.035 - i * space, line, fontsize=9.3, color=ink)


def save(f, p):
    p.savefig(f)
    plt.close(f)


with PdfPages(OUT / "Spindle-and-support-drawings.pdf") as pdf:
    f = figure(
        "Output spindle and two D sections",
        "S01    |    One stainless steel blank, centered on Z. Datum Z0 is the installed pod reference.",
        1,
    )
    ax = panel(f, [0.045, 0.14, 0.33, 0.70], (-19, 17), (11, 51))
    sec(ax, "01 Integral output spindle", "XZ")
    ax.axvline(0, color=rule, lw=0.6, ls="--")
    dim(ax, (-15, 13.54), (-15, 49.60), "36.06 overall")
    dim(ax, (-11.65, 11.95), (11.65, 11.95), "Ø23.30 flange")
    dim(ax, (8.5, 28.87), (8.5, 36.85), "7.98 D length")
    dim(ax, (7, 36.85), (7, 49.60), "12.75")
    for z in [
        13.54,
        14.66,
        16.25,
        18.31,
        19.20,
        19.75,
        23.75,
        25.29,
        28.87,
        29.52,
        36.85,
        43.45,
        49.6,
    ]:
        ax.plot([-0.2, 0.2], [z, z], color=muted, lw=0.7)
    block(
        f,
        0.41,
        0.83,
        "Keeper and drive nose",
        [
            "Turn keeper Ø15.14 max, lower face Z13.54, lip top Z14.66.",
            "Groove Ø10.86, Z14.66–16.25. Six flats on Ø17.50 across corners",
            "(15.155 AF), Z16.25–18.59. Flange Ø23.30, Z18.31–19.20.",
            "Machine nose, flange and axis from one blank. Break hex edges 0.05.",
            "Bearing abutment Ø7.10 at Z19.75, corner radius ≤0.15.",
        ],
    )
    block(
        f,
        0.41,
        0.605,
        "Journals, dog drive and pin bores",
        [
            "Lower bearing seat Z19.75–23.75. Match measured bore +0.001–0.003.",
            "Idler journal Ø5.990–5.996. Finish Ra ≤0.4 μm, TIR ≤0.010 to journal.",
            "Mill flat X+2.320 ±0.006, Z28.87–36.85. Clock flats together ±0.25°.",
            "Ø0.997 nominal cross bores along Y at Z25.290 and 29.520 ±0.010.",
            "Select steel pins for 0.002–0.008 interference, finished length 8.00.",
            "Upper shank Ø4.398 ±0.004, flat X+1.700 ±0.006 to Z49.60.",
            "M2×0.4–6H to Z43.45. Drill Ø1.60, allow drill point to Z42.97.",
        ],
    )
    ax = panel(f, [0.43, 0.12, 0.17, 0.20], (-4.2, 4.2), (-4, 4))
    sec(ax, "01 Integral output spindle", "XY", (0, 0, 32))
    ax.axvline(0, color=rule, lw=0.6)
    dim(ax, (0, -3.35), (2.32, -3.35), "2.320", 0.08)
    ax = panel(f, [0.68, 0.12, 0.17, 0.20], (-3.6, 3.6), (-3, 3))
    sec(ax, "01 Integral output spindle", "XY", (0, 0, 42))
    ax.axvline(0, color=rule, lw=0.6)
    dim(ax, (0, -2.6), (1.70, -2.6), "1.700", 0.08)
    f.text(
        0.42,
        0.085,
        "Trial shaft material 17-4PH H900. Finish-grind critical journals after heat treatment.",
        fontsize=8.1,
        color=muted,
    )
    save(f, pdf)
    f = figure(
        "Bearing mounts and axial retention",
        "S02    |    Two EZO MR126ZZ, 6 × 12 × 4. Fixed lower outer ring and axially floating upper outer ring.",
        2,
    )
    ax = panel(f, [0.04, 0.45, 0.36, 0.39], (-18.8, 22), (-20, 21))
    sec(ax, "06 Lower bearing bridge", "XY", (0, 0, 22.0))
    for i, (x, y) in enumerate(POSTS, 1):
        ax.text(x + 1, y + 1, "P" + str(i), fontsize=8, color=muted)
    ax.axvline(0, color=rule, lw=0.6)
    ax.axhline(0, color=rule, lw=0.6)
    ax = panel(f, [0.045, 0.15, 0.35, 0.25], (-10, 10), (18.5, 25.8))
    sec(ax, "06 Lower bearing bridge", "XZ")
    sec(ax, "08 Lower keeper plate", "XZ", color=muted)
    dim(ax, (-5.5, 18.7), (5.5, 18.7), "Ø11.00 abutment", 0.13)
    block(
        f,
        0.42,
        0.835,
        "Locating and floating bearing seats",
        [
            "Bridge blanks 6061-T6. Finish both in shared setup at measured axes.",
            "Lower spigot Ø17.994 ±0.003. Deck bore Ø18.000–18.012 over Z19.55–21.35.",
            "Lower outer shoulder Z19.75, front keeper Z23.76. Select annular shim",
            "to leave 0.005–0.025 free at room temperature after torque.",
            "Lower bore = received OD +0.003–0.012 diametral; upper bore = OD",
            "+0.015–0.035 diametral, align within Ø0.025 to the lower bearing.",
            "Upper stops Z42.70 and 47.16. Axial float is intentionally available.",
            "Both stop apertures Ø11.00, inner shoulder Ø7.10, corner R≤0.15.",
        ],
        0.027,
    )
    block(
        f,
        0.42,
        0.54,
        "Bridge / deck fasteners and datums",
        [
            "Posts at PCB holes XY (4.6044,−14.1707), (9.9700,−11.0729), (−4,17).",
            "Deck Ø2.18 thru + 90° countersink Ø3.96 underneath, three M2×8.",
            "Lower arms Z21.35–22.95, upper Z43.05–45.15. PCB Z39.84–40.64.",
            "Paired Ø2.596 ±0.002 pilots, L0.73, at bridge interfaces. First socket",
            "Ø2.610 +0.004. Second is 2.610 × 2.89 slot along the P1–P2 line.",
            "Third support plain. Tower top Ø1.766 pilot, Z39.84–41.15, then M1.4",
            "to Z46.80. Spacer lower bore Ø1.790. Three M1.4 nuts retain upper bridge.",
            "3 keeper screws M1.4×3 at R7.32 / 0°,120°,240°. Upper heads 90° flush.",
            "Measure center distance to the installed motor in a drilled assembly jig.",
        ],
        0.026,
    )
    f.text(
        0.428,
        0.194,
        "Pin load washers Ø8.5 / Ø6.08. Select 0.18–0.24 stock or grind to fit.",
        fontsize=9,
        color=muted,
    )
    f.text(
        0.428,
        0.156,
        "Lower inner spacer Ø7.10 / Ø6.07. Select to leave 0.005–0.020 to lower pin.",
        fontsize=9,
        color=muted,
    )
    f.text(
        0.428,
        0.118,
        "Install bearing forces through the mating race only. Record actual starting torque.",
        fontsize=9,
        color=muted,
    )
    save(f, pdf)
    f = figure(
        "Dog collar, selector and handwheel",
        "S03    |    Positive torque transfer uses machined flats. Crown the dog entries 0.03–0.06, deburr and polish contact faces.",
        3,
    )
    ax = panel(f, [0.05, 0.57, 0.31, 0.23], (-7, 8), (27.5, 35.8))
    sec(ax, "02 Sliding D dog collar", "XZ")
    dim(ax, (-5.6, 28.02), (5.6, 28.02), "Ø11.20", 0.10)
    ax = panel(f, [0.04, 0.34, 0.34, 0.22], (-2, 28), (-9, 9))
    sec(ax, "03 Tapped selector fork", "XY", (0, 0, 32.0))
    dim(ax, (4.13, -7.9), (26.56, -7.9), "22.43", 0.16)
    ax = panel(f, [0.04, 0.09, 0.34, 0.22], (-22, 22), (43.6, 54))
    sec(ax, "05 D-bore handwheel", "XZ")
    dim(ax, (-20.03, 44.7), (20.03, 44.7), "Ø40.06 max", 0.10)
    block(
        f,
        0.41,
        0.83,
        "C54400 bronze sliding collar",
        [
            "Bore Ø6.048 ±0.006 with flat X+2.352 ±0.007. Finish Ra ≤0.8 μm.",
            "Three dogs at 120°, radial bounds R4.61–5.55, sectors 63.5°–116.5°",
            "plus 120° and 240°. Dogs start Z28.95 and terminate at Z30.29.",
            "Body shoulder Ø11.20, Z30.26–30.77. Lower lip Ø9.56 to Z31.16.",
            "Waist Ø7.80 to Z33.00; upper lip Ø9.56 to Z34.06.",
        ],
    )
    block(
        f,
        0.41,
        0.603,
        "17-4PH fork and small fastener",
        [
            "R4.13 inside and R7.45 outside. Sector ±68°, Z31.39–32.79.",
            "Stem width 2.34, Z31.56–32.76 and tongue width 1.76,",
            "Z31.52–33.32. Tip X26.56. Tap M1.2×0.25–6H axially at Y0,",
            "Z32.42 from the tip. Minor drill Ø0.95. Full engagement ≥2.3.",
            "The existing service cap guides the tongue. Selector stroke 2.35.",
        ],
    )
    block(
        f,
        0.41,
        0.37,
        "Upper sleeve, track and wheel",
        [
            "Upper sleeve D Ø4.432, flat X1.725. Ø7.10 inner-ring shoulder",
            "at Z42.93, matched Ø6 journal ends Z46.76. Bottom Z36.85.",
            "Encoder wheel Ø14.60, top Z38.50. Preserve original 24-period",
            "high/low optical track at R7.0. Apply finish and inspect both channels.",
            "Wheel 6061-T6. D Ø4.440, flat 1.735 between Z46.93 and 49.90.",
            "Ø6.80 recess at Z49.90, steel washer Ø6.40/2.20 × 0.50 and M2×6.",
            "Removing the keyed upper journal and wheel frees the collar for axial service.",
        ],
        0.028,
    )
    save(f, pdf)
    f = figure(
        "Service stack and incoming inspection",
        "S04    |    Check each of the nine cartridges. STEP solids use nominal major thread envelopes. Taps and fastener gauges govern.",
        4,
    )
    ax = panel(f, [0.038, 0.20, 0.33, 0.66], (-14, 17), (13, 54))
    for n, c in [
        ("01 Integral output spindle", ink),
        ("04 Keyed encoder and upper journal", "#537c75"),
        ("06 Lower bearing bridge", "#71978f"),
        ("07 Floating upper bearing bridge", "#71978f"),
        ("10 Ground inner spacer", "#bb6c39"),
        ("05 D-bore handwheel", "#8c9893"),
    ]:
        sec(ax, n, "XZ", color=c)
    ax.axvline(0, color=rule, lw=0.6, ls="--")
    for z, s0 in [
        (19.75, "fixed race"),
        (26, "idler"),
        (30.26, "dogs"),
        (37.85, "codewheel"),
        (42.93, "float race"),
    ]:
        ax.annotate(
            s0,
            (3.3, z),
            (8.9, z + 1),
            fontsize=8,
            color=muted,
            arrowprops=dict(arrowstyle="-", color=muted, lw=0.6),
        )
    block(
        f,
        0.40,
        0.835,
        "Read these dimensions at assembly",
        [
            "Select lower journal above its measured inner bore by 0.001–0.003.",
            "Select the running journal ≤ lower bearing bore minus 0.002 for passage.",
            "Cover points on radial cross-pins during bearing assembly/removal.",
            "45T bore Ø6.018–6.030 on Ø5.990–5.996. Diametral clearance 0.022–0.040.",
            "Shim the idler to 0.02–0.08 axial endfloat; target 0.04, nominal CAD 0.03.",
            "45T bottom/top faces Z26.00/28.80. Washers bear only its inner lands.",
            "Upper sleeve inner bore X flat against shaft. Clamp the inner ring stack",
            "with the M2 screw. Confirm ≥0.05 clearance to sleeve tip and ≥0.10",
            "between shaft tip and washer after measuring actual bearing width.",
        ],
        0.027,
    )
    block(
        f,
        0.40,
        0.516,
        "Shop controls and trial proof",
        [
            "Bearing-seat TIR ≤0.010, relative bearing axis Ø0.025. Use a fitted",
            "mandrel to locate the motor at 15.50 ±0.02. Check tooth contact both ways.",
            "General turned and milled dimensions ±0.05 unless individually specified.",
            "Measure endplay, loading/release drag and shaft/runout with actual parts.",
            "Index at zero load into a dog window. Verify manual rotation both ways",
            "without backdriving the motor at full release. Check pull-out with cup",
            "keeper seated. Verify output backlash and flag motion on actual optics.",
            "Use the actual measured instrument load to set acceptance torque. The",
            "worksheet’s 0.10 N·m reversal and ±10 N axial loads are trial targets.",
        ],
        0.027,
    )
    f.text(
        0.404,
        0.185,
        "Trial use requires load, clamp-slip and repeated-life measurements on physical parts.",
        fontsize=9,
        color=muted,
    )
    f.text(
        0.404,
        0.145,
        "Pair whirled/reamed bosses, shafts and rings by serial. Use a puller on pressed fits.",
        fontsize=9,
        color=muted,
    )
    save(f, pdf)
