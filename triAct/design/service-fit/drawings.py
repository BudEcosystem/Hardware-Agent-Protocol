"""Revision sheets of the five finished parts. Cross sections are recovered from the released STEP files."""

import math
from pathlib import Path
import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

P = Path(__file__).resolve().parent
CAD = P / "cad"
R = P / "review"
OLD = P.parent / "service-spindle"
INK = "#182c30"
STEEL = "#4c7779"
BRONZE = "#b07942"
LIGHT = "#cbd5d0"


def fig(n, title, sub):
    f = plt.figure(figsize=(11.69, 8.27))
    f.text(0.055, 0.928, title, fontsize=22, color=INK)
    f.text(0.057, 0.891, sub, fontsize=10, color=STEEL)
    f.text(
        0.055,
        0.035,
        "TRIACT   /   LOW-PLAY CARTRIDGE     •     MILLIMETRES     •     DO NOT SCALE",
        fontsize=8.5,
        color=STEEL,
    )
    f.text(0.92, 0.035, f"{n} / 3", fontsize=9, color=STEEL)
    return f


def panel(f, r, xb, yb):
    a = f.add_axes(r)
    a.set_aspect("equal")
    a.set_xlim(*xb)
    a.set_ylim(*yb)
    a.axis("off")
    return a


def sec(ax, path, plane="XY", offset=(0, 0, 0), c=INK, movez=0):
    shape = cq.importers.importStep(str(path)).val()
    s = cq.Workplane(plane, origin=offset).newObject([shape]).section().val()
    for edge in s.Edges():
        pts, _ = edge.sample(max(2, round(edge.Length() / 0.08)))
        ax.plot(
            [v.x for v in pts],
            [v.y if plane == "XY" else v.z + movez for v in pts],
            color=c,
            lw=1.12,
        )


def dim(a, p, q, txt):
    a.annotate(
        "",
        xy=q,
        xytext=p,
        arrowprops=dict(arrowstyle="<->", lw=0.8, color=STEEL, shrinkA=0, shrinkB=0),
    )
    x = (p[0] + q[0]) / 2
    y = (p[1] + q[1]) / 2
    a.text(
        x,
        y,
        txt,
        color=STEEL,
        fontsize=8,
        ha="center",
        va="bottom" if p[1] == q[1] else "center",
        rotation=0 if p[1] == q[1] else 90,
        bbox=dict(facecolor="white", edgecolor="none", pad=0.4),
    )


def text(f, x, y, title, lines):
    f.text(x, y, title, fontsize=12.2, color=INK, weight="bold")
    for i, t in enumerate(lines):
        f.text(x, y - 0.032 - i * 0.027, t, fontsize=9.3, color=INK)


shaft = CAD / "01 Integral output spindle.step"
collar = CAD / "02 Sliding D dog collar.step"
sleeve = CAD / "04 Keyed encoder and upper journal.step"
wheel = CAD / "05 D-bore handwheel.step"
bridge = CAD / "07 Floating upper bearing bridge.step"
with PdfPages(R / "Fit-revision-drawings.pdf") as pdf:
    f = fig(
        1,
        "Dog collar and opposed shaft flats",
        "F01   |   Supersedes the two single-flat sections and the former sliding dog flanks. Datum A is the ground idler journal.",
    )
    a = panel(f, [0.05, 0.44, 0.36, 0.40], (-6.4, 6.4), (-6.4, 6.4))
    sec(
        a,
        P.parent / "service-gears/review/45T-idler.step",
        offset=(0, 0, 29.6),
        c=STEEL,
    )
    sec(a, collar, offset=(0, 0, 29.6), c=BRONZE)
    a.axhline(0, color=LIGHT, ls="--", lw=0.5)
    a.axvline(0, color=LIGHT, ls="--", lw=0.5)
    f.text(
        0.061,
        0.43,
        "Section Z29.60    •    Fixed dogs in teal, sliding dogs in bronze",
        fontsize=8.7,
        color=STEEL,
    )
    a = panel(f, [0.055, 0.115, 0.158, 0.255], (-3.6, 3.6), (-3.5, 3.5))
    sec(a, shaft, offset=(0, 0, 32))
    dim(a, (-2.32, -3.32), (2.32, -3.32), "4.640")
    a = panel(f, [0.247, 0.115, 0.144, 0.245], (-2.6, 2.6), (-2.75, 2.75))
    sec(a, shaft, offset=(0, 0, 42))
    dim(a, (-1.7, -2.57), (1.7, -2.57), "3.400")
    f.text(0.065, 0.105, "Lower section, Z32", fontsize=8.5, color=STEEL)
    f.text(0.253, 0.105, "Upper section, Z42", fontsize=8.5, color=STEEL)
    text(
        f,
        0.444,
        0.832,
        "Sliding clutch  /  C54400",
        [
            "Three sectors at 120°. Nominal full-depth flank angles +60.60° and",
            "+119.40° from +X, repeated at +120° and +240°. R4.61–5.55.",
            "Full-depth flanks begin at Z29.17. At Z28.95, relieve each flank by",
            "2.00° and loft the entrance over 0.22. Crown contact edges ≤0.015.",
            "Specify tangential flank placement ±0.010 at R4.70 on both gear",
            "and collar. Indicate each dog set on its own finished running bore.",
            "Maximum radial eccentricity 0.007 gear, 0.006 collar. Verify all three.",
            "Turn bore Ø6.017 ±0.003 and cut the opposed flat faces at",
            "X = ±2.334, each face ±0.003 from A. Finish sliding faces Ra ≤0.4 µm.",
        ],
    )
    text(
        f,
        0.444,
        0.521,
        "Integral spindle  /  17-4PH H900",
        [
            "Lower running diameter Ø5.990–5.996 and flats X = ±2.320,",
            "each ±0.003 from A, Z28.87–36.85. Upper Ø4.398 ±0.004 and",
            "flats X = ±1.700, each ±0.003, Z36.85–50.10. Finish after heat treat.",
            "Maintain flat straightness plus twist over the engaged length within",
            "the allocated 0.004 mm total form/thermal/cleanliness budget.",
            "Upper sleeve Ø4.432 and wheel Ø4.440 bores each have flats",
            "X = ±1.716, each ±0.003. Protect and gauge longitudinal corners.",
            "Keep the journal grinding, pin locations and axial shims in base sheet S01.",
            "Hand slide the matched clean collar through 2.35 mm without wedging.",
        ],
    )
    f.text(
        0.446,
        0.185,
        "All flank locations are inspected on the actual machined parts.",
        fontsize=9,
        color=STEEL,
    )
    f.text(
        0.446,
        0.144,
        "The lead permits unloaded indexing by hand. At random phase the hard dogs block.",
        fontsize=8.7,
        color=STEEL,
    )
    pdf.savefig(f)
    plt.close(f)
    f = fig(
        2,
        "Upper bearing and electronics clearance",
        "F02   |   Raised bearing seat. Preserve PCB height, optical track and the three bridge arm mounting surfaces.",
    )
    a = panel(f, [0.04, 0.30, 0.4, 0.53], (-11, 17), (38, 54))
    sec(a, bridge, "XZ", c=STEEL)
    sec(a, wheel, "XZ", c=INK)
    sec(a, sleeve, "XZ", c=BRONZE)
    sec(a, OLD / "cad/09 Upper keeper plate.step", "XZ", c=STEEL, movez=0.50)
    a.add_patch(
        Rectangle(
            (5.275, 40.64),
            10.45,
            1.65,
            facecolor="#acc4b8",
            edgecolor=STEEL,
            linewidth=0.6,
        )
    )
    a.text(10.5, 41.2, "U1 courtyard", ha="center", fontsize=8)
    a.axvline(0, color=LIGHT, lw=0.6, ls="--")
    dim(a, (-7.8, 47.43), (-7.8, 43.43), "4.00")
    f.text(
        0.06,
        0.307,
        "Section through Y0. Green shows the source PCB component envelope.",
        fontsize=8.1,
        color=STEEL,
    )
    text(
        f,
        0.055,
        0.246,
        "Positive stack checks",
        [
            "Actual washer-to-shaft clearance 0.30. Screw-floor reserve 1.45.",
            "Upper outer travel room 0.23 each way at nominal bearing width.",
            "Retain the lower bearing location and 0.02–0.08 idler endfloat.",
        ],
    )
    text(
        f,
        0.47,
        0.832,
        "Upper carrier  /  6061-T6",
        [
            "Shift the central hub and 3 blind keeper taps +0.50 mm in Z.",
            "Hub underside Z42.98. Outer stop Z43.20, upper stop Z47.66.",
            "Arm feet Z43.05, top Z45.15. Retain all three pillar and pilot datums.",
            "Keep the complete Ø11.00 inner abutment and match the outer",
            "bore to measured bearing OD +0.015–0.035 mm diametral.",
            "M1.4 screws and upper cap move up 0.50. Cap top Z48.36.",
            "Use shoulder corner R≤0.15. Check installed bearing drag and float.",
        ],
    )
    text(
        f,
        0.47,
        0.568,
        "Encoder sleeve, handwheel and screw",
        [
            "Encoder track retains its axial datum. Upper inner shoulder Z43.43,",
            "journal ends Z47.26. Lower-to-upper bearing center distance 23.68.",
            "Wheel inner shoulder Z47.43. Turn relief to R9.15 and Z48.90,",
            "then blend down to Z48.20 at R9.85. The complete keeper is R≤8.68.",
            "Washer seat Z50.40, Ø6.80 recess. Retain M2×6 screw and washer.",
            "Spindle tip Z50.10. Full-depth M2×0.4–6H tap ends at Z43.45.",
            "Clamp through inner ring. Wheel and spindle still share 2.67 mm of flats.",
        ],
    )
    text(
        f,
        0.47,
        0.316,
        "Gauge the populated stack",
        [
            "Nominal controller-to-hub underside is 0.69. Package envelope 0.15,",
            "board bow 0.10, total metal/board location 0.05 leave 0.39 mm.",
            "With minimum 3.88 ring width, pocket error 0.04, clamp 0.03,",
            "support 0.05 and axial excursion 0.03, keeper-to-wheel gap ≥0.27.",
            "Check PCB and wheel gap under final nut/screw preload.",
        ],
    )
    pdf.savefig(f)
    plt.close(f)
    f = fig(
        3,
        "Interchangeable cup register and gauges",
        "F03   |   One relieved male profile fits all three accepted receiver sizes. Preserve the captive fork and cup.",
    )
    a = panel(f, [0.065, 0.42, 0.32, 0.405], (-10, 10), (-10, 10))
    sec(a, shaft, offset=(0, 0, 17.3))
    for i in range(6):
        ang = math.pi / 3 * i
        r = 8.95
        p = (r * math.cos(ang), r * math.sin(ang))
        q = (r * math.cos(ang + math.pi / 3), r * math.sin(ang + math.pi / 3))
        a.plot((p[0], q[0]), (p[1], q[1]), lw=0.65, color=BRONZE)
    dim(a, (0, -7.72), (0, 7.72), "15.440 AF")
    a.axhline(0, color=LIGHT, lw=0.6, ls="--")
    f.text(
        0.064,
        0.414,
        "Z17.30. Bronze outline is the nominal cup socket.",
        fontsize=8.7,
        color=STEEL,
    )
    a = panel(f, [0.07, 0.117, 0.30, 0.235], (-11, 11), (-1, 19))
    sec(a, P / "tooling/GO receiver plug.step", "XZ")
    f.text(0.067, 0.115, "Working GO plug, axis section", fontsize=8.7, color=STEEL)
    text(
        f,
        0.444,
        0.832,
        "Male drive nose  /  same shaft blank",
        [
            "Hexagon across flats 15.440 ±0.006. Turn across corners Ø17.716",
            "±0.012. Lower lead starts Z16.25 at AF 15.15, full drive at Z16.45.",
            "Keep the original integral flange, keeper groove and lip height.",
            "Limit remaining drive-edge break to 0.020 at straight working flank.",
            "Clock flats to existing receiver. Nominal engaged full-height band",
            "Z16.45–18.10. Inspect face parallelism, concentricity and seating.",
        ],
    )
    text(
        f,
        0.444,
        0.598,
        "Three original sockets  /  conditioned and gauged",
        [
            "Each pair of flats 15.490–15.522. Internal corner R≤0.30. Require",
            "centered entry error ≤0.010 radially, form/remaining thermal ≤0.004.",
            "Accept dimensions across the specified operating temperature and",
            "humidity range. An as-printed face can require finishing or rejection.",
            "Gauge depth 1.95. GO 15.491 ±0.001, NO-GO 15.521 ±0.001.",
            "Turn plug corners Ø17.78 and inspect each flat against a datum.",
            "A tight pair can mask loose neighbours. Measure each face separately",
            "and measure angular motion with the actual loaded, locked assembly.",
        ],
    )
    text(
        f,
        0.444,
        0.321,
        "Bench acceptance",
        [
            "Verify all three cup sizes seat, close and pull free with their normal",
            "keeper and release pin. Apply both torque signs to a sacrificial knob.",
            "Record breakaway torque, cuff slip, cup creep, release effort, optical",
            "and stage positioning. Report actual motion per controlled microscope.",
        ],
    )
    pdf.savefig(f)
    plt.close(f)
