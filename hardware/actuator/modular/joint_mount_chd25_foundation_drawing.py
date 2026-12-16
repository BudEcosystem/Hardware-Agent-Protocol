"""Export the plate machining outline and six-axis bench reaction sheet."""

from collections import Counter
from pathlib import Path
import json

import cadquery as cq
import ezdxf
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle

post = Path(__file__).resolve().parent / "generated/post-mount"
out = post / "chd-25/foundation"
plate = cq.importers.importStep(str(post / "chd-20/foundation/support-plate.step"))
face = plate.faces(">Z").val()
drawing = ezdxf.new("R2010", units=ezdxf.units.MM)
model = drawing.modelspace()
for edge in face.Edges():
    if edge.geomType() == "CIRCLE":
        model.add_circle(edge.arcCenter().toTuple()[:2], edge.radius())
    else:
        assert edge.geomType() == "LINE"
        model.add_line(*(v.toTuple()[:2] for v in edge.Vertices()))
dxf = out / "support-plate-mm.dxf"
drawing.saveas(dxf)
reopened = ezdxf.readfile(dxf)
assert reopened.units == ezdxf.units.MM
entities = list(reopened.modelspace())
circles = [
    (round(e.dxf.center.x, 6), round(e.dxf.center.y, 6), round(e.dxf.radius, 6))
    for e in entities
    if e.dxftype() == "CIRCLE"
]
assert len(entities) == 13 and Counter(r for x, y, r in circles) == {
    28: 1,
    3.3: 4,
    4.5: 4,
}
assert {(x, y) for x, y, r in circles if r == 4.5} == {
    (-75, -75),
    (-75, 75),
    (75, -75),
    (75, 75),
}
assert {(x, y) for x, y, r in circles if r == 3.3} == {
    (-58, 0),
    (58, 0),
    (0, -58),
    (0, 58),
}
react = json.loads((out / "reactions.json").read_bytes())
with PdfPages(out / "six-axis-bench-mount.pdf") as pdf:
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.06, 0.92, "Six-axis bench mounting plate", fontsize=24)
    fig.text(
        0.06,
        0.87,
        "CHD-25 original clocking  /  top view  /  dimensions in mm",
        fontsize=11,
    )
    ax = fig.add_axes(
        [0.05, 0.12, 0.56, 0.68], aspect="equal", xlim=(-115, 115), ylim=(-115, 115)
    )
    ax.axis("off")
    ax.add_patch(Rectangle((-90, -90), 180, 180, fill=False, lw=1.5))
    for x, y, r in circles:
        ax.add_patch(Circle((x, y), r, fill=False))
        ax.plot(x, y, "+", color="#53646b", ms=4, mew=0.6)
    ax.axhline(0, color="grey", ls="-.", lw=0.5)
    ax.axvline(0, color="grey", ls="-.", lw=0.5)
    for a, b, where, text in [(-90, 90, -104, "180"), (-75, 75, 103, "150")]:
        for x in (a, b):
            ax.plot([x, x], [75 if where > 0 else -90, where], color="grey", lw=0.6)
        ax.annotate(
            "", (a, where), (b, where), arrowprops=dict(arrowstyle="<->", lw=0.9)
        )
        ax.text(
            0,
            where,
            text,
            ha="center",
            va="center",
            bbox=dict(facecolor="white", edgecolor="none", pad=2),
        )
    fig.text(0.64, 0.72, "Plate and hole schedule", fontsize=15)
    lines = [
        "Steel plate, 180 × 180 × 12",
        "Ø56 through at center",
        "4 × Ø6.6 through on Ø116 PCD,",
        "at 0°, 90°, 180° and 270°",
        "4 × Ø9 through on a 150 × 150 square",
        "",
        "The top surface is 10 mm below the",
        "arm datum. The underside is 22 mm",
        "below the arm datum. Maintain access",
        "to the four foot screws from below.",
        "",
        "DXF and plate STEP use the plate center",
        "as the X/Y origin. The bench needs its",
        "own anchor and underside detail.",
    ]
    fig.text(0.64, 0.67, "\n".join(lines), fontsize=11, va="top", linespacing=1.4)
    fig.text(
        0.06,
        0.04,
        "Engineering prototype • Nominal geometry • Confirm the actual frame, fastener fit, material and tolerances before machining.",
        fontsize=9,
    )
    pdf.savefig(fig)
    plt.close(fig)
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.06, 0.92, "Mounting reactions and stability", fontsize=24)
    fig.text(
        0.06,
        0.85,
        "Level bench, original six-axis arrangement, 0.25 kg payload and up to 10 N in any direction at the work point.",
        fontsize=11,
    )
    columns = [
        "Load case",
        "Interface",
        "Uplift (N)",
        "Compression (N)",
        "Shear bound (N)",
    ]
    data = []
    for key, label in [
        ("static", "Static"),
        ("stop_start_150", "15°/s stop onset at 150°/s²"),
    ]:
        for name, row in react["reactions"][key].items():
            data.append(
                [
                    label,
                    name,
                    *[
                        f"{row[k]['value']:.1f}"
                        for k in ("uplift_n", "compression_n", "shear_upper_n")
                    ],
                ]
            )
    ax = fig.add_axes([0.055, 0.44, 0.89, 0.35])
    ax.axis("off")
    tbl = ax.table(
        cellText=data,
        colLabels=columns,
        cellLoc="center",
        bbox=(0, 0, 1, 1),
        colWidths=[0.30, 0.20, 0.14, 0.19, 0.17],
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(10)
    for (i, j), cell in tbl.get_celld().items():
        cell.set_linewidth(0.4)
        cell.set_edgecolor("#a1b1bb")
        if i == 0:
            cell.set_facecolor("#e3edf1")
    msg = (
        f"The arm and base stack weigh {react['arm_kg'] + react['base_stack_kg']:.2f} kg in this model. The center of mass falls outside the loose plate\n"
        f"in {react['gravity_com_outside_plate_poses']:,} of {react['nominal_clear_poses']:,} sampled poses, by as much as {react['max_com_overhang_mm']:.1f} mm under gravity alone.\n\n"
        "Each value is a per-fastener maximum for its column in a rigid, equal-stiffness pattern. The maxima can occur at\n"
        "different poses and force directions. Fastener pretension, friction, local contact, frame flexibility and fatigue require\n"
        "separate verification. The frame-anchor locations are four points at X/Y = ±75 mm on the underside of the plate.\n\n"
        "The modeled stops prescribe deceleration. Drive delay, power-loss response and installed harness forces require\n"
        "measurements on the restrained first article. No installation tightening torque has been established."
    )
    fig.text(0.06, 0.38, msg, fontsize=11, linespacing=1.45, va="top")
    pdf.savefig(fig)
    plt.close(fig)
