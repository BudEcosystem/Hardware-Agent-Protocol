"""Produce shop views and coordinate dimensions from the released docking geometry."""

import json
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
fit = json.loads((OUT / "dock-fit.json").read_text())
mech = json.loads((OUT / "mechanics.json").read_text())
ink = "#193036"
accent = "#14766f"
light = "#e0eeea"
soft = "#eff3f3"


def title(fig, number, subtitle):
    fig.text(
        0.06,
        0.935,
        "TriAct   /   Slide reader dock",
        fontsize=23,
        color=ink,
        fontweight="bold",
    )
    fig.text(0.06, 0.885, subtitle, fontsize=14, color=accent)
    fig.text(
        0.06,
        0.045,
        "Dimensions in mm   •   R4 world coordinates   •   Orthographic, do not scale",
        fontsize=8,
        color=ink,
    )
    fig.text(
        0.94,
        0.045,
        f"Prototype shop reference   /   {number} of 3",
        fontsize=8,
        color=ink,
        ha="right",
    )


def ax(fig, rect, xlim, ylim, xlabel, ylabel):
    a = fig.add_axes(rect)
    a.set(xlim=xlim, ylim=ylim, aspect="equal", xlabel=xlabel, ylabel=ylabel)
    a.spines[["top", "right"]].set_visible(False)
    a.tick_params(labelsize=8)
    a.grid(True, alpha=0.16)
    a.set_axisbelow(True)
    return a


def box(a, x, y, w, h, fc=soft, ec=ink, lw=1, ls="-"):
    a.add_patch(
        Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec, linewidth=lw, linestyle=ls)
    )


def circ(a, x, y, r, fc="white", ec=accent):
    a.add_patch(Circle((x, y), r, facecolor=fc, edgecolor=ec, linewidth=1.25))


def call(a, name, xy, offset):
    a.annotate(
        name,
        xy,
        offset,
        textcoords="offset points",
        fontsize=8.4,
        color=ink,
        arrowprops={"arrowstyle": "-", "color": accent, "lw": 0.8},
        bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.89, "pad": 1},
    )


def note(fig, y, heading, paragraph, width=62):
    fig.text(
        0.555, y, heading, fontsize=11.5, fontweight="bold", color=accent, va="top"
    )
    lines = textwrap.wrap(paragraph, width=width, break_long_words=False)
    fig.text(
        0.555,
        y - 0.037,
        "\n".join(lines),
        fontsize=9.2,
        color=ink,
        va="top",
        linespacing=1.35,
    )


def dim(a, p, q, label, offset=(0, 0)):
    a.annotate("", p, q, arrowprops=dict(arrowstyle="<->", lw=0.8, color=accent))
    a.annotate(
        label,
        (np.array(p) + q) / 2,
        xytext=offset,
        textcoords="offset points",
        ha="center",
        color=accent,
        fontsize=8,
        bbox=dict(facecolor="white", edgecolor="none", pad=0.5),
    )


with PdfPages(OUT / "shop-drawing.pdf") as pdf:
    fig = plt.figure(figsize=(11.69, 8.27))
    title(fig, 1, "Receiver and detachable plate   /   Plan")
    a = ax(
        fig,
        [0.065, 0.20, 0.43, 0.58],
        (-220, -109),
        (-115, -30),
        "X  /  mm",
        "Y  /  mm",
    )
    box(a, -213, -106, 62, 65, light)
    box(a, -160, -94, 19.35, 42, soft)
    box(a, -139.35, -94, 20.35, 42, soft)
    box(a, -154, -84.72, 28, 23.22, "white", accent)
    box(a, -213, -106, 58, 65, "none", ink, 1, "--")
    for x, y in [(-207, -100), (-160, -94), (-197, -47)]:
        circ(a, x, y, 3.1, light)
    for y in [-99, -48]:
        circ(a, -189, y, 2.00325)
    circ(a, -200, -73, 2.50)
    circ(a, -200, -73, 10, "none", accent)
    for y in [-90, -56]:
        a.plot([-153, -115], [y, y], ":", color=accent, lw=1.3)
    call(a, "round pin", (-189, -99), (7, -12))
    call(a, "diamond pin", (-189, -48), (8, 10))
    call(a, "M5 screw", (-200, -73), (-18, -20))
    call(a, "post pocket", (-140, -73), (-10, -15))
    dim(a, (-186, -48), (-186, -99), "51", (7, 0))
    note(
        fig,
        0.815,
        "Fixed receiver",
        "Machine saddle/land as one piece. Stock pocket and split cheek seat on the existing cast foot at Z24. Keep nominal 1.30 clearance between split halves. Machine lower shelf X −213…−151, Y −106…−41, Z25.5…32.",
    )
    note(
        fig,
        0.65,
        "Clamp around existing upright",
        "Upright nominal X −154…−126, Y −84.5…−61.5. Pocket Y −84.72…−61.50. Fit the two X flats to the measured post, preserving split travel. Front stripe relief spans X −143.45…−136.55, Y −85.60…−84.50 above Z31.5.",
    )
    note(
        fig,
        0.47,
        "Machined relief and clamp screws",
        "At Z32…49 relieve left saddle to X −154.8 along Y −94…−52. Drill two coaxial X bores at Y −90 and −56, Z40. Use Ø4.5 clearance in cheek and M4×0.7 in shoe with ≥10 engaged threads. Use 33 mm working underhead screw length.",
    )
    note(
        fig,
        0.28,
        "Three support pads",
        "Machine 3 × Ø6.2 in one setup. Top Z36. Centres (−207,−100), (−160,−94), (−197,−47). Finish receiver register after hard coating/masking. Preserve seating-height change under 0.0025 between clean re-dockings.",
    )
    pdf.savefig(fig)
    plt.close(fig)
    fig = plt.figure(figsize=(11.69, 8.27))
    title(fig, 2, "Pins and captive fastener   /   Sections")
    a = ax(
        fig, [0.075, 0.185, 0.42, 0.60], (-216, -153), (20, 65), "X  /  mm", "Z  /  mm"
    )
    box(a, -213, 25.5, 60, 6.5, light)
    box(a, -213, 36, 58, 9, "#c6d6d8")
    box(a, -202.1, 25.4, 4.2, 6.7, "white")
    box(a, -202.85, 35.9, 5.7, 6.1, "white")
    box(a, -202.1, 42, 4.2, 3.1, "white")
    box(a, -202.48, 25, 4.96, 7, soft)
    box(a, -201.85, 32, 3.7, 13.5, soft)
    box(a, -204.5, 45, 9, 3, soft)
    box(a, -210, 48, 20, 9.5, light)
    box(a, -191, 26, 4, 15.4, "white")
    a.plot(
        [-191, -190.57, -187.43, -187, -187], [41.4, 42.4, 42.4, 41.4, 26], color=accent
    )
    call(a, "thumb knob Ø20", (-210, 53), (-3, 20))
    call(a, "retaining thread", (-202.1, 43), (-44, -16))
    call(a, "pin, projected", (-189, 41.4), (17, 22))
    dim(a, (-157, 36), (-157, 45), "9", (8, 0))
    dim(a, (-157, 25.5), (-157, 32), "6.5", (9, 0))
    note(
        fig,
        0.815,
        "Removable plate and pins",
        "Plate 58 × 65 × 9. Underside X −213…−155, Y −106…−41 at Z36. Match-ream two bores Ø4.005…4.008 from underside at X −189, Y −99 and −48. Use Ø5.22 mouth reducing to bore at Z36.55. Finish plate after attachment to tube.",
    )
    note(
        fig,
        0.635,
        "Round and diamond keys",
        "Hardened ground pins Ø3.998…4.000. Effective lands from Z36 to 41.4; taper to Ø3.14 at Z42.4. Relieve the diamond to 3.60 across Y above Z32. Permanently retain fixed shanks Z26…32. Match X spacing of both holes to assembled pins, ≤0.003 error.",
    )
    note(
        fig,
        0.455,
        "Captive M5 × 0.8",
        "Axis (−200,−73). Shoe thread Z25.5…32. Plate running clearance Ø5.7 Z36…42, retainer tapped Z42…45. Spindle thread Z25…32, relieved Ø3.70 neck to Z45.5, Ø9 bearing boss Z45…48, Ø20 × 9.5 knob. Tap-drill solids represent threads in native CAD.",
    )
    note(
        fig,
        0.269,
        "Functional checks",
        "Back up ≥8 mm to clear lower receiver by 1 mm. Slide the frame up 18 mm. The restricted plate thread catches the traveling 7 mm working thread when the carrier is lifted by its knob. Carry by the frame. Validate ≥260 N seating preload under commanded hand tightening.",
    )
    pdf.savefig(fig)
    plt.close(fig)
    fig = plt.figure(figsize=(11.69, 8.27))
    title(fig, 3, "Frame weldment and cross-pinned seat   /   Side view")
    a = ax(
        fig, [0.075, 0.175, 0.42, 0.615], (-222, -34), (27, 315), "Y  /  mm", "Z  /  mm"
    )
    box(a, -203.5, 45, 160.5, 25, light)
    box(a, -203.5, 70, 25, 191.5, light)
    box(a, -203.5, 261.5, 53.5, 25, light)
    box(a, -150, 261.5, 12.4, 25, soft)
    a.plot([-142, -124.1238], [274, 258.627], lw=4, color=accent)
    dim(a, (-211, 70), (-211, 261.5), "191.5", (-10, 0))
    dim(a, (-203.5, 294), (-150, 294), "53.5", (0, 2))
    dim(a, (-203.5, 36), (-43, 36), "160.5", (0, -10))
    call(a, "stem", (-140, 273), (9, 18))
    note(
        fig,
        0.815,
        "Stock and joints",
        "Cut 25 × 25 × 2 EN AW-6060-T6 square tube to 160.5, 191.5 and 53.5. All three centre on X −170, mast Y −191. Orient members at right angles. Use continuous low-profile perimeter joints at the two mast ends. Keep welds outside datum bores and optical corridor.",
    )
    note(
        fig,
        0.64,
        "Joining plate and socket",
        "Weld lower member to plate and head block to upper tube. Machine register/post-critical faces and bores after welding. Shape block from X −182.5…−149, Y −150…−137.6, Z261.5…286.5. Use a Ø16.8 socket boss extending 10 from the stem datum.",
    )
    ends = np.array(mech["beam_nodes_mm"][-2:])
    u = (ends[1] - ends[0]) / np.linalg.norm(ends[1] - ends[0])
    v = np.cross(u, [0, 0, 1])
    v /= np.linalg.norm(v)
    note(
        fig,
        0.465,
        "Oblique optical stem",
        "Bore Ø10.50 from P = (−162,−142,274) along unit axis "
        + str(tuple(np.round(u, 5).tolist()))
        + ". Capture the Ø10.4 stem. Cross-ream Ø3.02 through stem and block at P + 5u. Pin Ø3 × 16 along "
        + str(tuple(np.round(v, 5).tolist()))
        + ".",
    )
    note(
        fig,
        0.266,
        "Pose and inspection",
        "Fixture receiver and mounted head under working load before bonding the socket and cross pin with retaining compound. Set nominal optical entrance pupil (−128.639,−94.060,247.774), aim at (−26,−32,156.635). Include cable pull, datum return, total load and destructive coupon checks in prototype acceptance.",
    )
    pdf.savefig(fig)
    plt.close(fig)
