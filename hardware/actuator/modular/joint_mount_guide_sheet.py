"""Dimension the guide, its interface and its first-article load test on printable sheets."""

import json
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle, Circle
import numpy as np
from pickup_guide_geometry import BORE_RADIUS, CURVATURE, ENTRY, EXIT, THROAT

OUT = Path(__file__).resolve().parent / "generated/post-mount/positioning/station-guide"
ink = "#193944"
bronze = "#be864b"
blue = "#4e8091"
plt.rcParams.update(
    {"font.size": 9, "axes.spines.top": False, "axes.spines.right": False}
)


def title(fig, heading, sub):
    fig.text(0.065, 0.929, heading, fontsize=21, weight="bold", color=ink)
    fig.text(0.065, 0.888, sub, fontsize=10, color=ink)


def foot(fig, n):
    fig.text(
        0.065,
        0.032,
        "TriAct   /   Removable microscope station guide   /   Bench article",
        color=ink,
    )
    fig.text(0.925, 0.032, str(n), ha="right", color=ink)


def note(fig, x, y, label, body):
    fig.text(x, y, label, weight="bold", fontsize=11, color=ink)
    fig.text(x, y - 0.029, body, va="top", linespacing=1.48)


with PdfPages(OUT / "guide-design.pdf") as pdf:
    f = plt.figure(figsize=(11.7, 8.3))
    title(
        f,
        "Guided pickup station",
        "Installation detail   •   Four repeated stationary fixtures use the existing rotating socket.",
    )
    for i, n in enumerate(("seated", "service")):
        a = f.add_axes([0.06 + 0.455 * i, 0.38, 0.433, 0.44])
        a.imshow(plt.imread(OUT / (n + ".png")))
        a.axis("off")
    note(
        f,
        0.067,
        0.35,
        "Seated",
        "The Ø12 mm journal enters the bronze liner before\nthe arbor reaches the socket. The rotating tool and\nthree arm primitive types retain their current geometry.",
    )
    note(
        f,
        0.524,
        0.35,
        "Service arrangement",
        "Four socket-head screws retain the yoke. A round\npin locates its center and a relieved second pin sets\nclock. An in-place bore gauge references the arbor.",
    )
    f.text(
        0.067,
        0.13,
        "Quantities per station    1 yoke   ·   1 liner   ·   1 reworked post   ·   4 screws   ·   2 locating pins",
        color=ink,
    )
    foot(f, 1)
    pdf.savefig(f)
    plt.close(f)
    f = plt.figure(figsize=(11.7, 8.3))
    title(
        f,
        "Machining and inspection datums",
        "Dimensions in millimetres   •   Axial zero at the front of the post. Vertical zero at the arbor axis, 236 above the bench.",
    )
    a = f.add_axes([0.085, 0.50, 0.41, 0.32])
    a.set_aspect("equal")
    a.add_patch(Rectangle((-24, -17), 48, 34, fill=False, lw=2, ec=blue))
    a.add_patch(Circle((0, 0), 8, fill=False, ec=ink))
    for y in (-18, 18):
        for z in (-11, 11):
            a.add_patch(Circle((y, z), 2.25, fill=False, ec=ink))
    for y in (-16, 16):
        a.add_patch(Circle((y, 0), 1.5075, fill=False, ec=bronze, lw=2))
    a.axhline(0, lw=0.6, ls="--", color="grey")
    a.axvline(0, lw=0.6, ls="--", color="grey")
    a.set(
        xlim=(-28, 28),
        ylim=(-20, 20),
        xlabel="Tangential Y (mm)",
        ylabel="Vertical Z (mm)",
        title="Yoke mounting face as seen from the tool",
    )
    a = f.add_axes([0.56, 0.50, 0.38, 0.32])
    a.set_aspect("equal")
    xx = np.linspace(ENTRY, EXIT, 202)
    rr = BORE_RADIUS + CURVATURE * np.maximum(THROAT - xx, 0) ** 2
    for sg in (1, -1):
        a.fill_between(xx, sg * rr, sg * 9, facecolor=bronze, edgecolor=ink, lw=1)
    a.axhline(0, lw=0.6, ls="--", color="grey")
    a.set(
        xlim=(-31, -20.5),
        ylim=(-10, 10),
        xticks=[-30, -25, -21.5],
        xlabel="Axial X (mm)",
        ylabel="Radius from center (mm)",
        title="Bronze sleeve section",
    )
    note(
        f,
        0.067,
        0.39,
        "Mount and machine from the installed arbor axis",
        "Back plate 48 × 34 × 6. Central relief Ø16. Four Ø4.5 clearance\nholes on a 36 × 22 pattern. Tap matching M4 holes 10 deep,\nallow pilot depth for full thread. Yoke pin seats Ø3.015 at\nY = ±16, Z = 0. Post pin seats 6.5 deep with 5 mm pin seating.",
    )
    note(
        f,
        0.524,
        0.39,
        "Finish the working bore after retaining the liner",
        "Nominal OD 18, length 8.5. Inlet Ø15.6 at X = −30. Bore\nØ12.08 from X = −25 to −21.5. For X from −30 to −25,\nradius = 6.04 + 0.0704 (X + 25)². Gauge running clearance,\nretention, concentricity and service fit on the finished post.",
    )
    f.text(
        0.067,
        0.121,
        "Machine to the STEP datums. Record actual fits before selecting press interference, retention method and fastener preload.",
        fontsize=9,
    )
    foot(f, 2)
    pdf.savefig(f)
    plt.close(f)
    f = plt.figure(figsize=(11.7, 8.3))
    title(
        f,
        "Transverse load and first-article measurements",
        "Quasi-static calculations   •   10 N tangential load   •   Effective radial mounting stiffness 100 N/mm   •   Sliding coefficient 0.15",
    )
    rows = json.loads((OUT / "approach.json").read_bytes())
    x = np.array([25 - r["withdrawal_mm"] for r in rows])
    a = f.add_axes([0.10, 0.53, 0.39, 0.25])
    a.plot(x, [r["lateral_mm"] for r in rows], lw=2.5, color=blue)
    a.axhline(0.25, color=bronze, ls="--")
    a.axvspan(15, 25, alpha=0.08, color="green")
    a.set(
        xlabel="Insertion stroke (mm)",
        ylabel="Arbor-axis offset (mm)",
        title="Free approach through engagement",
    )
    a = f.add_axes([0.56, 0.53, 0.37, 0.25])
    a.plot(
        x,
        [r["guide_radial_n"] for r in rows],
        label="Radial reaction",
        color=blue,
        lw=2.5,
    )
    a.plot(
        x,
        [abs(r["axial_drag_n"]) for r in rows],
        label="Axial resistance",
        color=bronze,
        lw=2,
    )
    a.set(xlabel="Insertion stroke (mm)", ylabel="Force (N)", title="Guide load")
    a.legend(frameon=False)
    note(
        f,
        0.067,
        0.39,
        "Gauge the station before applying load",
        "Measure journal runout, arbor end float and mounted liner axis.\nCycle the socket in both directions and at representative clock\nangles. Reinstall the yoke and repeat the alignment measurement.",
    )
    note(
        f,
        0.533,
        0.39,
        "Record under load",
        "With a calibrated force gauge, capture 0, ±2 and ±10 N and\nzero returns. Independently measure journal travel, guide and\npost deflection, axial force, turning torque and temperature.\nCompare stiffness, capture, release, wear and retained fit.",
    )
    f.text(
        0.067,
        0.13,
        "The shaded interval shows the approximate near-arbor portion. The target lateral limit during engagement is 0.25 mm.",
        fontsize=9,
    )
    foot(f, 3)
    pdf.savefig(f)
    plt.close(f)
