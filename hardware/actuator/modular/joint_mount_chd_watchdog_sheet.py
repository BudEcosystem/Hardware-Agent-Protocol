"""Produce the printable review sheet for the reference CHD command watchdog."""

import json
from pathlib import Path

from reportlab.lib.colors import HexColor, white
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


ROOT = Path(__file__).resolve().parent
WD = (
    ROOT
    / "generated/post-mount/chd-20/simulation/13000/engaged-stops/independent-watchdog"
)


def draw():
    report = json.loads((WD / "registered/acceptance.json").read_bytes())
    trials = json.loads((WD / "registered/logic-trials.json").read_bytes())["trials"]
    live = report["live"]
    pdf = Canvas(str(WD / "watchdog-review.pdf"), pagesize=(820, 585))
    pdf.setTitle("CHD-20-100 • Independent stop permission")
    ink = HexColor("#172936")
    teal = HexColor("#006f67")
    amber = HexColor("#a54d1b")

    def label(x, y, value, size=11, *, bold=False, color=ink):
        pdf.setFillColor(color)
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        pdf.drawString(x, y, value)

    pdf.setFillColor(HexColor("#edf5f4"))
    pdf.rect(0, 494, 820, 91, fill=1, stroke=0)
    label(32, 555, "TRIACT  /  FOUR-AXIS MICROSCOPE PICKUP", 11, bold=True, color=teal)
    label(32, 516, "Independent stop permission", 30, bold=True)
    label(32, 466, "Routed 3.3 V reference interposer", 16, bold=True)
    board = ImageReader(str(WD / "electronics/assembled.png"))
    pdf.drawImage(
        board,
        32,
        246,
        width=345,
        height=205,
        preserveAspectRatio=True,
        anchor="c",
        mask="auto",
    )
    label(32, 230, "54 x 38 mm   /   22 placements   /   4 mounting holes", 10)
    label(403, 466, "Time to withdraw permission", 16, bold=True)
    label(403, 443, "Maximum over the simulated clock and component corners", 10)
    channel_max = max(
        r["last_witness_to_stop_ms"] for r in trials if r["scenario"] in (6, 7)
    )
    rows = [
        ("Original command timer", report["original_timeout_max_ms"], amber),
        ("Revised command timer", report["source_timeout_max_ms"], teal),
        ("Single clock failure", channel_max, teal),
        ("External circuit, last edge", report["circuit_width_ms"][1], teal),
    ]
    origin, scale = 403, 14
    for i, (name, delay, color) in enumerate(rows):
        y = 411 - i * 42
        label(origin, y, name, 11)
        pdf.setFillColor(color)
        pdf.rect(origin, y - 13, scale * delay, 7, fill=1, stroke=0)
        label(711, y - 9, f"{delay:.2f} ms", 11, bold=True, color=color)
    pdf.setDash(2, 2)
    pdf.setStrokeColor(ink)
    pdf.line(origin + 20 * scale, 268, origin + 20 * scale, 426)
    label(669, 249, "20 ms target", 9)
    pdf.setFillColor(ink)
    pdf.rect(32, 184, 756, 25, fill=1, stroke=0)
    for x, s in [
        (42, "LIVE HMS FAULT TRIAL"),
        (263, "PLANT INPUT"),
        (382, "FLOOR MARGIN"),
        (523, "AGENT DECISION"),
    ]:
        label(x, 192, s, 9, bold=True, color=white)
    names = {
        "receiver-stall": "Receiver ceased applying commands",
        "common-clock-stall": "Both clocks stopped",
        "timer-omitted": "External timer omitted, both clocks stopped",
    }
    for i, r in enumerate(live):
        y = 165 - i * 23
        label(42, y, names[r["case"]], 10)
        label(263, y, f"{r['delay_ms']} ms", 10)
        label(382, y, f"{r['floor_mm']:+.3f} mm", 10)
        label(
            523,
            y,
            r["decision"].capitalize(),
            10,
            bold=True,
            color=teal if r["stop"] == "confirmed" else amber,
        )
    label(
        32,
        78,
        "Five recorded insertions exercised focus twice, both stage axes and illumination. The plant retained drive power.",
        11,
    )
    label(32, 56, "Bench work still required", 11, bold=True)
    label(
        32,
        39,
        "Verify the two pulse origins and drive input. Measure loaded braking, independent retention and tool displacement.",
        10,
    )
    pdf.save()


if __name__ == "__main__":
    draw()
