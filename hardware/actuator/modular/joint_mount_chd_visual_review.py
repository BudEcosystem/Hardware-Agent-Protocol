"""Generate the optical comparison sheet from the archived model inputs and adjudicated runs."""

import json
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

OUT = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/simulation/13000/visual-transfer"
)


def read(p):
    return json.loads(p.read_text())


def run():
    c = canvas.Canvas(str(OUT / "visual-review.pdf"), pagesize=(840, 595))
    c.setTitle("TriAct image-guided specimen transfer")

    def text(x, y, s, size=11, bold=False, color="#193840"):
        c.setFillColor(HexColor(color))
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(x, y, s)

    def head(n, title, sub):
        text(
            28,
            556,
            "TriAct   /   CHD-20-100   /   microscope benchmark",
            11,
            True,
            "#117879",
        )
        text(28, 521, title, 25, True)
        text(28, 498, sub)
        c.setStrokeColor(HexColor("#83a6a4"))
        c.line(28, 480, 812, 480)
        text(
            28,
            18,
            "RECORDED SPECIMEN     /     SIMULATED OPTICS, SHAFTS AND ARM     /     LIVE MODEL",
            9,
            True,
        )
        text(769, 18, n, 9, True)

    head(
        "1 / 2",
        "Can the model locate the bead from pixels?",
        "The only inputs to the visual reader are the image, native-pixel rulers and the localization instruction.",
    )
    challenge = read(OUT / "blind-challenge/challenge.json")
    for idx, r in enumerate(challenge["cases"]):
        x = 28 + idx * 198
        title = {
            "original": "Original",
            "flip-x": "Horizontal reflection",
            "flip-y": "Vertical reflection",
            "no-bead": "Read noise only",
        }[r["case"]]
        c.drawImage(
            str(OUT / "blind-challenge" / (r["case"] + ".png")), x, 256, 186, 186
        )
        text(x, 232, title, 13, True)
        v = r["visual_measurement"]
        text(
            x,
            211,
            (
                f"Model ({v['x']:.1f}, {v['y']:.1f})"
                if v["status"] == "located"
                else "Model held the field"
            ),
        )
        if "error_px" in r:
            text(x, 191, f"Centroid error {r['error_px']:.2f} px")
    text(28, 140, "How the measurement reaches the arm", 16, True)
    for i, s in enumerate(
        [
            "Each stationary camera receipt identifies the native exposure. A hash check binds its pixels to the displayed preview.",
            "The model estimates X and Y. Dial correction equals the measured pixel offset divided by the calibrated stage scale.",
            "The simulated pickup acquires the knob through HMS. A subsequent burst independently verifies the resulting field.",
            "Coarse focus, exposure control and the scientific evaluator also use conventional image measurements.",
        ]
    ):
        text(28, 115 - 19 * i, s)
    c.showPage()
    head(
        "2 / 2",
        "Stage and focus on recorded optical fields",
        "The same signed arm installation visits focus, stage X, stage Y and illumination as required by each acquired field.",
    )
    cases = [read(p) for p in sorted(OUT.glob("*/visual-audit.json"))]
    for i, field in enumerate(("liu-row-8", "zeiss-lls7")):
        x = 29 + i * 397
        folder = OUT / (field + "-local")
        v = read(folder / "visual-audit.json")
        shots = v["visual_observations"]
        for j, r in enumerate([shots[0], shots[-1]]):
            c.drawImage(
                str(folder / "visual-inputs" / (r["frame_id"] + ".png")),
                x + j * 137,
                311,
                128,
                128,
            )
        text(
            x,
            453,
            ("Liu published bead, row 8", "Zeiss Lattice Lightsheet 7")[i],
            14,
            True,
        )
        text(x, 293, "After coarse survey", 10)
        text(x + 137, 293, "Last visual read", 10)
    for x, s in [
        (28, "Field / refinement"),
        (210, "Outcome"),
        (340, "HMS moves"),
        (445, "Frames"),
        (541, "XY error, px"),
        (660, "Z error, sections"),
    ]:
        text(x, 250, s, 11, True, "#117879")
    table = []
    for r in cases:
        name = r["case"]
        y = 223 - 21 * len(table)
        table.append(name)
        title = (
            (
                "Liu 8"
                if r["field"] == "liu-row-8"
                else "Liu 17" if r["field"] == "liu-row-17" else "Zeiss"
            )
            + " / "
            + ("local" if name.endswith(("-local", "-limit")) else "full")
        )
        for x, s in [
            (28, title),
            (210, r["outcome"].replace("_", " ")),
            (340, str(r["leased_operations"])),
            (445, str(r["frames"])),
            (541, f"{r['final_xy_error_px']:.2f}"),
            (660, f"{r['final_z_error_sections']:.2f}"),
        ]:
            text(x, y, s)
    text(
        28,
        97,
        "XY error uses the independent source reference. Z error is measured in acquired sections.",
        11,
    )
    text(
        28,
        76,
        "Liu data: Liu Biophotonics Lab, MIT. Zeiss data: Nicolas Chiaruttini and Romain Guiet, CC BY 4.0.",
        10,
    )
    c.showPage()
    c.save()


if __name__ == "__main__":
    run()
