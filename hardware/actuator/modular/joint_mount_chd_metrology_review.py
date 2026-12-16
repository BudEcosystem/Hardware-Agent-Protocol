"""Assemble the two-page inspection and commissioning worksheet from CAD and solve results."""

import json
from pathlib import Path
import numpy as np
from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20/metrology"
DARK = "#162F37"
TEAL = "#146D70"
DIM = "#526F76"


def make():
    c = canvas.Canvas(str(OUT / "metrology-review.pdf"), pagesize=(840, 600))
    c.setTitle("CHD load and angle fixture")

    def label(x, y, s, size=11, bold=False, color=DARK):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.setFillColor(HexColor(color))
        c.drawString(x, y, s)

    def line(x, y, xx, yy, color=DIM, w=0.8):
        c.setStrokeColor(HexColor(color))
        c.setLineWidth(w)
        c.line(x, y, xx, yy)

    def header(n, title, sub):
        label(30, 565, "TriAct  /  CHD-20-100 metrology", 11, True, TEAL)
        label(30, 529, title, 25, True)
        label(31, 507, sub, 11)
        line(30, 493, 810, 493)
        label(
            30,
            20,
            "RESTRAINED FIRST ARTICLE     /     MACHINED FIXTURE     /     DIMENSIONS IN mm",
            9,
            True,
            TEAL,
        )
        label(775, 20, n, 9, True, TEAL)

    header(
        "1 / 2",
        "Differential angle target and opposed load fixture",
        "The cross plate mounts on the standard TA90-A output face. Two reversible clevises apply an in-plane couple.",
    )
    mesh = np.load(OUT / "fixture-mesh.npz")
    xyz = mesh["Cross plate v"]
    t = xyz[mesh["Cross plate f"]]
    top = t[np.all(np.isclose(t[:, :, 2], 170), axis=1)]
    edges = {}
    for tri in top:
        for i in range(3):
            edge = tuple(
                sorted(tuple(np.round(p[:2], 4)) for p in (tri[i], tri[(i + 1) % 3]))
            )
            edges[edge] = edges.get(edge, 0) + 1
    ox, oy, scale = 229, 291, 1.52
    for (a, b), n in edges.items():
        if n == 1:
            line(
                ox + a[0] * scale,
                oy + a[1] * scale,
                ox + b[0] * scale,
                oy + b[1] * scale,
                TEAL,
                1.25,
            )
    for side in (-1, 1):
        x = ox + side * 100 * scale
        line(x, oy - 5, x, oy - 153)
        line(x - 3, oy - 147, x + 3, oy - 153)
        y = oy + side * 80 * scale
        line(ox + 8 * scale, y, 428, y)
        line(422, y - 4, 428, y + 4)
        c.setFillColor(HexColor("#B05D20"))
        c.circle(ox + 8 * scale, y, 2.7, fill=1, stroke=0)
    line(ox - 100 * scale, oy - 150, ox + 100 * scale, oy - 150)
    label(170, 122, "200 load-pin centers", 12, True)
    line(425, oy - 80 * scale, 425, oy + 80 * scale)
    c.saveState()
    c.translate(440, 240)
    c.rotate(90)
    label(0, 0, "160 probe baseline", 11, True)
    c.restoreState()
    label(32, 460, "Plate plan at Z170", 13, True)
    label(32, 88, "Probe contacts lie on the same +X edge at X8 and Z165.", 10)
    label(
        32,
        71,
        "Plate underside Z160. Use the lower pilot, key seat and four M6 seam fasteners.",
        10,
    )
    c.drawImage(
        str(OUT / "fixture.png"),
        460,
        240,
        345,
        245,
        preserveAspectRatio=True,
        anchor="c",
    )
    label(477, 218, "Reversible steel clevis, 2 required", 13, True)
    for i, s in enumerate(
        [
            "18 wide x 41 long x 24.4 high. Clear fork gap 11.",
            "Upper cheek bore 6.10. Lower cheek tapped M5 x 0.8.",
            "M6 x 1 input in web at pin mid-plane. Swivel to align.",
            "ISO 7379 shoulder 6 x 16 with M5 thread.",
            "Plate in 6061-T6, thickness 10. Load bores 6.20.",
            "Machine from STEP. Measure the actual load line,",
            "probe spacing and plate orthogonality on installation.",
        ]
    ):
        label(477, 195 - 18 * i, s, 10)
    c.showPage()
    header(
        "2 / 2",
        "Instrument response and model discrimination",
        "Study loads are two 40 N tangential pulls at 100 mm radius. Results apply to the modeled cross plate and example instruments.",
    )
    model = json.loads((OUT / "elasticity.json").read_text())[-1]
    validation = json.loads((OUT / "synthetic-validation.json").read_text())
    label(32, 463, "Plate-only elastic response at the finest mesh", 15, True)
    for x, s in [
        (32, "Ideal support"),
        (267, "Mesh"),
        (420, "Max read-pad angle"),
        (635, "Max load-bore angle"),
    ]:
        label(x, 437, s, 11, True, TEAL)
    for i, (name, modelname) in enumerate(
        [
            ("Full annular face", "clamped_face"),
            ("Four bolt footprints", "four_bolt_footprints"),
        ]
    ):
        y = 410 - i * 25
        rows = model["models"][modelname]["trials"]
        for x, s in [
            (32, name),
            (267, f"{model['tetrahedra']:,} tets"),
            (420, f"{max(abs(t['probe_arcmin']) for t in rows):.5f} arcmin"),
            (635, f"{max(abs(t['load_wing_arcmin']) for t in rows):.4f} arcmin"),
        ]:
            label(x, y, s)
    label(
        32,
        353,
        "Rigid-master verification must include the stands, seam, load lines and stator reference under both signed loads.",
        11,
    )
    line(32, 333, 808, 333)
    label(32, 303, "Held-out raw-readout benchmark", 15, True)
    for x, s in [
        (32, "Input stiffness"),
        (226, "Fitted stiffness, N m/rad"),
        (463, "Full reversal width, arcmin"),
        (689, "Held-out rows"),
    ]:
        label(x, 278, s, 11, True, TEAL)
    for i, k in enumerate(("5000", "13000")):
        v = validation[k]
        lo, hi = v["torsional_stiffness_nm_rad"]
        a, b = v["reversal_width_arcmin"]
        y = 251 - i * 24
        for x, s in [
            (32, k + " N m/rad"),
            (226, f"{lo:,.0f} to {hi:,.0f}"),
            (463, f"{a:.2f} to {b:.2f}"),
            (689, str(v["check_rows"]) + " consistent"),
        ]:
            label(x, y, s)
    line(32, 207, 808, 207)
    label(32, 178, "First-article sequence", 15, True)
    for i, s in enumerate(
        [
            "1. Inspect registers, preload and anchor restraint. Independently index a rigid master to each nominal target.",
            "2. Record both X heads, both signed torque branches, load-line geometry, temperature and stator rotation.",
            "3. Cross both approach directions with both load signs at each target. Keep independent cold, warm and remount sweeps.",
            "4. Fit and hold out entire runs. Rerun the arm with measured curves; verify loaded socket displacement and stopping.",
        ]
    ):
        label(32, 153 - 23 * i, s, 11)
    c.showPage()
    c.save()


if __name__ == "__main__":
    make()
