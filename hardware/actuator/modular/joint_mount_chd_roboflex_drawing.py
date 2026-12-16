"""Print the cable-specific liner section, guide dimensions and clamp clock worksheet."""

import csv
import json
import numpy as np
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen.canvas import Canvas
from joint_mount_chd_roboflex import DEST, ROOT, MIDDLE, SELECTED, mismatch


def run():
    evidence = json.loads((DEST / "motion.json").read_text())
    out = []
    for row, (j, lead) in zip(
        evidence["spans"],
        [(j, l) for j, group in enumerate((ROOT, MIDDLE, [SELECTED])) for l in group],
        strict=True,
    ):
        angle = row["reference_joint_deg"]
        natural = -np.rad2deg(mismatch(j, lead, np.deg2rad([angle]))[0])
        out.append(
            dict(
                joint=j + 1,
                lane=row["lane"],
                reference_pose_deg=angle,
                nominal_stripe_angle_from_target_x_deg=round(float(natural), 3),
                free_central_length_mm=round(1000 * row["central_free_m"], 2),
                peak_twist_deg=round(max(map(abs, row["twist_range_deg"])), 3),
                minimum_uniform_twist_length_mm=round(
                    row["required_free_twist_length_mm"], 2
                ),
            )
        )
    with (DEST / "clamp-clock.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    c = Canvas(str(DEST / "installation-drawing.pdf"), pagesize=landscape(A4))
    ink = colors.HexColor("#18383d")
    tone = colors.HexColor("#215e6c")

    def label(x, y, text, size=11, bold=False):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.setFillColor(ink)
        c.drawString(x, y, text)

    def header(title, sub):
        label(40, 545, title, 23, True)
        label(41, 521, sub)
        c.setStrokeColor(tone)
        c.line(40, 505, 800, 505)

    header(
        "CHD-20 power cable insert",
        "HELU 25469  |  All dimensions in mm  |  Dimensions govern  |  Prototype fit and bench drawing",
    )
    label(44, 466, "Four-channel liner at mid-height", 15, True)
    x, y, scale = 65, 349, 9
    path = c.beginPath()
    path.moveTo(x, y)
    path.lineTo(x, y - 5.5 * scale)
    path.lineTo(x + 42 * scale, y - 5.5 * scale)
    path.lineTo(x + 42 * scale, y)
    for axis in (36, 26, 16, 6):
        cx = x + axis * scale
        rad = 2.6 * scale
        path.lineTo(cx + rad, y)
        path.arcTo(cx - rad, y - rad, cx + rad, y + rad, 0, -180)
    path.close()
    c.setFillColor(colors.HexColor("#b7d5cd"))
    c.drawPath(path, fill=1)
    for axis in (6, 16, 26, 36):
        xx = x + axis * scale
        c.setDash(3, 2)
        c.line(xx, y + 25, xx, y - 40)
        c.setDash()
    label(72, 390, "Four grooves on 10 pitch. Outer axes are 6 from each end.")
    label(
        65,
        270,
        "42 overall width  |  5.5 half depth  |  14 axial length  |  R2 pocket corners",
    )
    label(
        65,
        246,
        "Free grooves 5.20 dia. Nominal jacket 5.50 dia. Radial interference 0.15.",
    )
    label(
        65,
        222,
        "Flare both axial ends by 0.75 radial over 0.75 axial. Straight land 12.50.",
    )
    label(533, 466, "Fixed bend guide", 15, True)
    c.setLineWidth(3)
    c.arc(545, 281, 689, 425, 0, 120)
    c.setLineWidth(1)
    label(537, 258, "120 degree turn at R51.50 centerline")
    label(537, 238, "6.00 dia groove for 5.50 dia jacket")
    label(537, 218, "Four channels on 10 pitch")
    label(44, 146, "Assembly quantity", 14, True)
    label(
        44,
        122,
        "Use ten identical liner halves across four joint clamps and one panel clamp. Fit one guide stack with two cheeks and three spacers.",
    )
    label(
        44,
        99,
        "Check the actual cable lot in all grooves. Confirm pull-out and insulation condition after cycling and at the measured hot condition.",
    )
    label(
        44,
        44,
        "CAD source and STEP define the flare, original metal hard stops, locating corners and mounting holes.",
        10,
    )
    c.showPage()
    header(
        "Clamp clock and twist setup",
        "Four independent DC branches  |  Arm base frame  |  Mounting clocks J1 90, J2 270, J3 0, J4 180 degrees",
    )
    label(
        43,
        465,
        "Set J1 to +15 degrees and J2/J3 to zero. Seat jackets without trapped twist before closing either grip.",
        13,
        True,
    )
    label(
        43,
        439,
        "The stripe starts along local clamp +X. At the other end, clock is measured about its forward local +Z, from target +X.",
    )
    label(
        43,
        417,
        "Angles below are signed geometric references for a straight, untwisted material stripe. Compare the relaxed real cable with the model.",
    )
    heads = [
        "Span / lane",
        "Far stripe (deg)",
        "Central length (mm)",
        "Peak twist (deg)",
        "Min. twisting length (mm)",
    ]
    xs = [46, 182, 316, 479, 615]
    for xx, s in zip(xs, heads):
        label(xx, 369, s, 10, True)
    for i, r in enumerate(out):
        vals = [
            f"J{r['joint']} / {r['lane']}",
            f"{r['nominal_stripe_angle_from_target_x_deg']:+.2f}",
            f"{r['free_central_length_mm']:.2f}",
            f"{r['peak_twist_deg']:.2f}",
            f"{r['minimum_uniform_twist_length_mm']:.2f}",
        ]
        for xx, v in zip(xs, vals):
            label(xx, 342 - i * 24, v)
    label(43, 161, "Bench measurements", 15, True)
    label(
        43,
        137,
        "Mark a longitudinal stripe and measure local rotation over known intervals during the actual trajectory. At 50 mm, 18 degrees is 360 deg/m.",
    )
    label(
        43,
        115,
        "Track clamp slip, local curvature and hysteresis. Combined bending, torsion and aging need an installed-life test.",
    )
    label(
        43,
        90,
        "Meter each isolated feed and return. Verify hot voltage drop, connector temperature and full-load stopping behavior before system release.",
    )
    c.save()


if __name__ == "__main__":
    run()
