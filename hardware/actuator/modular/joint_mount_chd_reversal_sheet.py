"""Plot joint clearance sensitivity and the live four-knob microscope results."""

import json
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "generated/post-mount/chd-20/simulation/13000/reversal"
NAMES = {
    "low": "0.5 arcmin / baseline",
    "high": "12 arcmin / baseline",
    "calibrated": "12 arcmin / exact take-up",
    "offset-calibration": "12 arcmin / 11.5 arcmin estimate",
    "encoder-feedback": "11.5 estimate / initial feedback",
    "retained-engagement": "11.5 estimate / retained engagement",
    "paired-feedback": "11.5 estimate / paired encoders",
}


def draw():
    data = json.loads((DEST / "sweep.json").read_bytes())
    c = Canvas(str(DEST / "reversal-review.pdf"), pagesize=(842, 595))
    c.setTitle("CHD-20-100 • Direction reversal and load-side feedback")
    ink, teal, red, amber, pale = map(
        HexColor, ("#18343d", "#08796f", "#ae4b36", "#d39a37", "#edf5f3")
    )

    def label(x, y, t, size=10, bold=False, color=ink):
        c.setFillColor(color)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(x, y, t)

    c.setFillColor(pale)
    c.rect(0, 505, 842, 90, fill=1, stroke=0)
    label(32, 565, "TRIACT   /   MECHANICAL PRECISION", 10, True, teal)
    label(32, 529, "Direction reversal at the microscope socket", 26, True)
    label(32, 477, "Five insertions across four controls", 15, True)
    label(32, 459, "Each nonzero width has 85 trials across 17 home conditions.", 10)
    label(32, 433, "Full play", 9, True)
    label(250, 433, "Pass", 9, True)
    label(290, 433, "Alignment", 9, True)
    label(347, 433, "Miss", 9, True)
    for i, g in enumerate(data["groups"]):
        y = 408 - 24 * i
        cases = g["cases"]
        counts = [
            sum(r["radial_and_tilt_pass"] is True for r in cases),
            sum(r["radial_and_tilt_pass"] is False for r in cases),
            sum(not r["capture_pass"] for r in cases),
        ]
        assert sum(counts) == len(cases)
        label(32, y, f"{g['width_arcmin']:g}'", 10)
        x = 70
        for count, color in zip(counts, [teal, amber, red], strict=True):
            length = 160 * count / len(cases)
            c.setFillColor(color)
            c.rect(x, y, length, 8, fill=1, stroke=0)
            x += length
        for x, count in zip((251, 305, 350), counts, strict=True):
            label(x, y, str(count), 10)
    label(32, 207, "The zero-play reference has five distinct insertions.", 10)
    label(32, 189, "A missed inlet ends the test before seated contact is solved.", 10)
    label(409, 477, "Live Claude and HMS", 15, True)
    label(409, 459, "Recorded bead volume, simulated drives and microscope", 10)
    label(409, 433, "Test", 9, True)
    label(642, 433, "Operations", 9, True)
    label(718, 433, "Outcome", 9, True)
    for i, (case, name) in enumerate(NAMES.items()):
        a = json.loads((DEST / case / "audit.json").read_bytes())
        live = json.loads((DEST / case / "result.json").read_bytes())
        ok = a["outcome"] == "done"
        y = 408 - 25 * i
        label(409, y, name, 10)
        label(654, y, str(len(live["arm_moves"])), 10)
        label(718, y, "Completed" if ok else "Held", 10, True, teal if ok else red)
    label(
        409, 219, "The estimate rows use 12 arcmin of actual simulated clearance.", 10
    )
    label(409, 201, "An arcminute is 1/60 of one degree. The optical image is", 10)
    label(409, 186, "evaluated separately from movement at the socket.", 10)
    c.setFillColor(pale)
    c.rect(32, 35, 778, 122, fill=1, stroke=0)
    label(46, 132, "What the bench must measure", 14, True)
    label(
        46,
        110,
        "Run the same output angle from both directions under independently measured torque.",
        11,
    )
    label(
        46,
        89,
        "Record upstream position, joint output and external tool position together. Supply instrument uncertainties.",
        11,
    )
    label(
        46,
        68,
        "Repeat after remounting and warm-up. The digital model assumes load-side feedback and a 100 N/mm station guide.",
        10,
    )
    label(
        46,
        50,
        "Its clearance values are scenarios. Physical joint accuracy, impact loading and power-off retention remain open.",
        10,
    )
    c.save()


if __name__ == "__main__":
    draw()
