"""Draw the candidate microscope result sheet from the solver and replay records."""

import json
from pathlib import Path
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
SIM = OUT / "simulation"


def read(path):
    return json.loads(path.read_bytes())


def draw():
    good = SIM / "13000/signed-bead"
    result = read(good / "result.json")
    mechanics = read(good / "mechanics.json")
    evidence = read(good / "replay.json")
    soft = read(SIM / "5000/live-bead/mechanics.json")["contacts"][-1]
    assert result["passed"] and result["answer"]["outcome"] == "done"
    sheet = canvas.Canvas(str(SIM / "microscope-review.pdf"), pagesize=(842, 595))
    sheet.setTitle("CHD-20-100 microscope trial")
    ink, sub, teal = map(HexColor, ("#14343c", "#52666b", "#087968"))

    def label(x, y, s, size=12, *, color=ink, bold=False):
        sheet.setFillColor(color)
        sheet.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        sheet.drawString(x, y, s)

    label(32, 549, "CHD-20-100  /  Microscope trial", 28, bold=True)
    label(
        32,
        521,
        "Live Claude decisions through HMS after CHD scanner commissioning. Simulated arm and recorded bead volume.",
        13,
        color=sub,
    )
    cad = Image.open(OUT / "chd-arm.png").convert("RGBA")
    photo = Image.new("RGB", cad.size, "white")
    photo.paste(cad, mask=cad.getchannel("A"))
    sheet.drawImage(
        ImageReader(photo), 32, 275, 363, 220, preserveAspectRatio=True, anchor="c"
    )
    label(
        32,
        262,
        "Four identical rotary primitives, two links and five elbows.",
        11,
        color=sub,
    )
    label(426, 481, "Loaded movement at the focus station", 17, bold=True)
    records = mechanics["contacts"]
    peak = max(
        max(r["loaded_motor_peak_nm"]) for r in records if "loaded_motor_peak_nm" in r
    )
    lateral = max(r["max_lateral_mm"] for r in records)
    lines = [
        ("Drive torsional stiffness", "13,000 Nm/rad assumed"),
        ("Installed guide stiffness", "100 N/mm assumed"),
        ("Peak loaded drive torque", f"{peak:.2f} Nm"),
        ("Worst engaged lateral error", f"{lateral:.4f} mm  /  0.25 mm limit"),
        (
            "Root bearing tilt bound",
            f"{mechanics['static_bearing_tilt_bound_nm'][0]:.2f} Nm",
        ),
        ("Configured mass", f"{mechanics['total_mass_kg']:.3f} kg"),
    ]
    for i, (name, value) in enumerate(lines):
        y = 445 - i * 25
        label(426, y, name, 11, color=sub)
        label(625, y, value, 12, bold=True)
    label(426, 277, "Soft drive trial", 14, bold=True)
    label(
        426,
        256,
        f"At 5,000 Nm/rad the inlet margin was {soft['free_capture_margin_mm']:.3f} mm.",
        12,
    )
    label(426, 238, "HMS refused insertion. All four dials stayed at zero.", 12)
    sheet.setStrokeColor(HexColor("#c8dbd6"))
    sheet.line(32, 222, 810, 222)
    label(32, 194, "Microscope evidence", 17, bold=True)
    photo = Image.open(good / "first-and-last.png")
    for i, caption in enumerate(["First exposure", "Final exposure"]):
        crop = photo.crop((30, 98 + 440 * i, 318, 386 + 440 * i))
        sheet.drawImage(ImageReader(crop), 32 + 142 * i, 66, 112, 112)
        label(32 + 142 * i, 49, caption, 11, color=sub)
    label(
        335,
        166,
        f"{len(result['arm_moves'])} leased operations   /   {len(result['trace'])} live model decisions",
        14,
        bold=True,
        color=teal,
    )
    label(
        335,
        140,
        f"{evidence['positions']} stationary frames and {evidence['during_motion']} during motion.",
        12,
    )
    label(
        335,
        117,
        f"{evidence['source_pixels']:,} pixels checked against the source volume.",
        12,
    )
    label(
        335,
        94,
        f"Maximum per-frame RMS difference {evidence['max_rms_dn']:.3f} intensity counts.",
        12,
    )
    label(
        335,
        60,
        "Unmeasured motor stiffness, bearing capacity and power-off retention",
        11,
        color=sub,
    )
    label(
        335,
        44,
        "remain first-article gates. The two frames use the same display scale.",
        11,
        color=sub,
    )
    sheet.save()


if __name__ == "__main__":
    draw()
