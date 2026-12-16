"""Render the installed CHD first-article review from CAD and KiCad renderings."""

from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
from PIL import Image


def render():
    base = Path(__file__).resolve().parent / "generated/post-mount"
    review = base / "review"
    clamp = base / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
    arm = clamp / "cable-spans/root/cabinet/guided/roboflex-25469"
    pdf = review / "chd-microscope-design.pdf"
    c = canvas.Canvas(str(pdf), pagesize=(900, 650), pageCompression=1, invariant=1)
    c.setTitle("TriAct CHD microscope arm | Assembly and first-article design")

    def page(title, subtitle):
        c.setFillColor(HexColor("#142833"))
        c.setFont("Helvetica-Bold", 23)
        c.drawString(28, 610, title)
        c.setFont("Helvetica", 11)
        c.drawString(29, 585, subtitle)

    def place(path, x, y, w, h):
        with Image.open(path) as im:
            factor = min(w / im.width, h / im.height)
            sw, sh = im.width * factor, im.height * factor
        c.drawImage(
            str(path),
            x + (w - sw) / 2,
            y + (h - sh) / 2,
            width=sw,
            height=sh,
            mask="auto",
        )

    def foot(t):
        c.setFillColor(HexColor("#253943"))
        c.setFont("Helvetica", 10)
        c.drawString(28, 19, t)
        c.showPage()

    page(
        "Installed four-axis microscope arm",
        "Four NA-CHD-20-100 joints, two straight links and five elbows. The cabinet and routed power leads are included in the 375-solid STEP.",
    )
    place(arm / "installed-hardware/installed-arm.png", 25, 37, 850, 536)
    foot(
        "Recorded focus-station pose with the HELU 25469 harness. The bench, stand and cabinet envelopes are installation fixtures."
    )
    page(
        "Pickup mounting at the last rotary output",
        "Four M6 x 12 screws seat in the 7075-T6 tool plate. Modeled thread penetration is 8.5 mm, with 1.5 mm to the rear face of the 10 mm flange.",
    )
    place(arm / "installed-hardware/pickup-fasteners.png", 15, 100, 415, 410)
    place(arm / "installed-hardware/pickup-exploded.png", 443, 100, 440, 410)
    foot(
        "Assembled and exploded views from the installed Blender model. Check usable thread, preload and loaded reversal on the first article."
    )
    page(
        "Exploded arm and rotary primitive",
        "The clamped arm view shows the structural assembly. The joint view identifies the stator carrier, drive and output adapter.",
    )
    place(clamp / "exploded-arm.png", 12, 95, 555, 455)
    place(base / "chd-20/exploded.png", 570, 112, 315, 410)
    foot(
        "Both mounts preserve the indexed faces. The current cable dressing is shown on the installed assembly sheet."
    )
    page(
        "Cable installation and reader PCB",
        "The cabinet guides four separate power branches. The workcell reader PCB connects the focus, X, Y and illumination stations.",
    )
    place(arm / "cabinet-detail.png", 18, 135, 418, 360)
    place(review / "reader-panel.png", 442, 213, 440, 290)
    place(review / "reader-bottom.png", 465, 61, 392, 155)
    foot(
        "The CHD contains its own motor driver. This PCB is the workcell reader. Native KiCad projects and board plots are in the review index."
    )
    page(
        "Parts for fit inspection",
        "Print the supplied fit models to check assembly geometry. The load-bearing design specifies machined components and purchased actuators.",
    )
    place(review / "printable-parts.jpg", 35, 42, 825, 530)
    foot(
        "The illustration is a selection from the fit-model archive. The latest HELU cable liner and guide files accompany the installed-arm STEP."
    )
    page(
        "Configured components and procurement",
        "Quantities below identify the four-axis microscope configuration. Source BOMs retain part-level specifications and installation conditions.",
    )
    rows = [
        (
            "Purchased rotary joint",
            "4 x NA-CHD-20-100. 48 V, 100:1, 58 N m rated at 30 rpm, 97 N m peak.",
        ),
        (
            "Repeatable arm primitives",
            "Four rotaries, two straight links and five indexed elbows. Follow primitive-order.csv for the clock of each receiving face.",
        ),
        (
            "Cable and revised hardware",
            "6.45119 m allocated HELU 25469, ten liner halves, two end cheeks, three guide spacers.",
        ),
        (
            "Installed BOM",
            "Use the Installed CHD build worksheet. The CAD crosswalk maps every solid to a bill item.",
        ),
        (
            "Terminal BOM and wire schedule",
            "cabinet-terminals/bom.csv and wire-schedule.csv in the guided cabinet folder.",
        ),
        (
            "Current cable substitutions",
            "roboflex-25469/bom.csv lists fitted liners, guide parts and cable allocation.",
        ),
        (
            "Reader board",
            "workcell/electronics contains the KiCad PCB, schematic and BOM.",
        ),
        (
            "First-article acceptance",
            "Measure bearing tilt under combined load, hot reversal, loaded socket offset and power-off retention.",
        ),
    ]
    for i, (h, body) in enumerate(rows):
        y = 547 - 61 * i
        c.setFillColor(HexColor("#193f4d"))
        c.setFont("Helvetica-Bold", 12)
        c.drawString(34, y, h)
        c.setFillColor(HexColor("#18252d"))
        c.setFont("Helvetica", 11)
        c.drawString(34, y - 19, body)
    foot(
        "The Installed CHD build worksheet maps the current assembly. CAD solids, circuit interfaces, sets and cut cable have distinct units."
    )
    c.save()


if __name__ == "__main__":
    render()
