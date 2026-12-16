"""Generate the jacket clamp inspection drawing from sections of the installed CAD meshes."""

import json
from pathlib import Path

import numpy as np
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen.canvas import Canvas

OUT = (
    Path(__file__).parent
    / "generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
)
W, H = landscape(A4)
DARK, TEAL = "#172E37", "#14675E"


def sections(c, axis, level, xdim, ydim, origin, scale):
    with np.load(OUT / "clamp-mesh.npz") as data:
        for key in data.files:
            if not key.endswith(" faces"):
                continue
            name = key.removesuffix(" faces")
            triangles = data[name + " vertices"][data[key]]
            heights = triangles[:, :, axis] - level
            crossing = (heights.min(axis=1) < 0) & (heights.max(axis=1) > 0)
            lines = c.beginPath()
            for pts, dz in zip(triangles[crossing], heights[crossing]):
                endpoints = []
                for i, j in [(0, 1), (1, 2), (2, 0)]:
                    if (dz[i] < 0) != (dz[j] < 0):
                        v = pts[i] + dz[i] / (dz[i] - dz[j]) * (pts[j] - pts[i])
                        endpoints.append(
                            (origin[0] + v[xdim] * scale, origin[1] + v[ydim] * scale)
                        )
                if len(endpoints) == 2:
                    lines.moveTo(*endpoints[0])
                    lines.lineTo(*endpoints[1])
            orange = name.startswith("jacket-") and name[-1].isdigit()
            c.setStrokeColor(
                HexColor(
                    "#BE531D"
                    if orange
                    else DARK
                    if ("liner" in name or "screw" in name)
                    else TEAL
                )
            )
            c.setLineWidth(0.83)
            c.drawPath(lines)


def title(c, sub):
    c.setFillColor(HexColor(DARK))
    c.setFont("Helvetica-Bold", 22)
    c.drawString(34, H - 42, "CHD-20   /   Four-channel post clamp")
    c.setFont("Helvetica", 10)
    c.drawString(35, H - 62, sub)


def notes(c, x, y, title, rows):
    c.setFillColor(HexColor(TEAL))
    c.setFont("Helvetica-Bold", 12)
    c.drawString(x, y, title)
    c.setFillColor(HexColor(DARK))
    c.setFont("Helvetica", 10)
    for i, row in enumerate(rows, 1):
        c.drawString(x, y - 17 * i, row)


def run():
    geo = json.loads((OUT / "geometry.json").read_bytes())
    c = Canvas(str(OUT / "clamp-inspection.pdf"), pagesize=(W, H))
    title(
        c,
        "Design dimensions in mm   /   Stator frame   /   Restrained first-article inspection",
    )
    sections(c, 2, 65.947, 0, 1, (296, 168), 3.65)
    notes(
        c,
        44,
        483,
        "Transverse section near Z66",
        [
            "Four nominal cable jackets appear in orange. The section intersects all six clamp screws."
        ],
    )
    notes(
        c,
        545,
        424,
        "Post saddles",
        [
            "Two nominal diameter 12 posts on R68.",
            f"Post centers {geo['post_pitch_mm']:.3f} apart.",
            "Pitch each screw pair 19.0. M4 x 25 from +Y.",
            "Diameter 4.4 clearance in the bridge.",
            "M4 x 0.7 through tapped caps. Pilot 3.3.",
            "Split gap 0.50 before tightening.",
        ],
    )
    notes(
        c,
        545,
        278,
        "Jacket cover",
        [
            "124 wide bridge. 62 wide cover.",
            "Cover screws at X +/-26, axes parallel to Y.",
            "Two M4 x 16 into bridge, 7.0 engagement.",
            "Four channel centers at Y64.",
            "X offsets -15, -5, +5 and +15.",
            "Z57 to Z75 metal; bore axes parallel to Z.",
        ],
    )
    notes(
        c,
        44,
        238,
        "Elastomer pocket and lands",
        [
            "Pocket 42.20 wide x 14.20 along Z, R2.10 corners. Each half is 5.50 deep.",
            "Insert 42.00 x 14.00, R2.00 corners. Two identical halves. Hard stops meet at Y64.",
            "Free groove diameter 6.00 for the example diameter 6.30 cable. Flare mouths 0.75.",
            "Metal relief diameter 8.40. Nominal radial jacket-to-metal clearance 1.05.",
        ],
    )
    notes(
        c,
        44,
        126,
        "Acceptance on the physical assembly",
        [
            "Check post pitch, OD and straightness. Verify plug routing and the complete insertion and removal paths.",
            "Measure retention, jacket deformation and cable function at the selected screw preload, temperature and bend radius.",
            "Fastener torque, material tolerances, coating allowance and elastomer compound require first-article qualification.",
        ],
    )
    c.showPage()
    title(
        c,
        "CAD assembly   /   Installed and exploded   /   Orange lengths show local jacket occupancy",
    )
    for x, name, label in [
        (28, "installed-joint", "Installed at the stator"),
        (423, "exploded-clamp", "Service assembly"),
    ]:
        c.drawImage(
            str(OUT / (name + ".png")),
            x,
            139,
            390,
            350,
            preserveAspectRatio=True,
            mask="auto",
        )
        c.setFont("Helvetica-Bold", 13)
        c.drawString(x + 16, 121, label)
    c.setFont("Helvetica", 10)
    c.drawString(
        44,
        78,
        "Per station: one bridge, two post caps, one jacket cap, two liner halves and six socket screws.",
    )
    c.drawString(
        44,
        61,
        "CAD estimate 138.81 g per station. Print files are dimensional samples. The proposed structure uses machined 6061-T6.",
    )
    c.showPage()
    c.save()


if __name__ == "__main__":
    run()
