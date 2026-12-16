"""Build a common-scale comparison from four acquired microscope frames."""

import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

F = (
    Path(__file__).resolve().parent
    / "generated/post-mount/dynamic-loads/power/brake-faults/sampled-controller/microscope-holdout"
)
acq = F / "ring-holdout"
report = json.loads((acq / "result.json").read_text())
shots = {}
last_motion = None
for call in report["calls"]:
    if call["name"] == "turn_knob":
        last_motion = call["args"]["knob"]
    if call["name"] == "stream_frames":
        shots[last_motion] = call["result"][-1]
assert shots["focus"]["frame_id"] == report["answer"]["frame_id"]
out = Image.new("RGB", (1280, 476), "#eef3f1")
d = ImageDraw.Draw(out)


def face(size, bold=False):
    f = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/" + f, size)


d.text((25, 17), "Four-knob microscope inspection", font=face(32, True), fill="#17383e")
d.text(
    (27, 65),
    "Claude through HMS   •   Holdout calibration slide   •   Identical linear 12-bit display scale",
    font=face(18),
    fill="#456269",
)
for i, (key, title) in enumerate(
    [
        (None, "Initial field"),
        ("light", "After illumination"),
        ("stage_y", "After X and Y"),
        ("focus", "Verified focus"),
    ]
):
    r = shots[key]
    p = acq / "frames" / (r["frame_id"] + ".png")
    assert hashlib.sha256(p.read_bytes()).hexdigest() == r["sha256"]
    raw = Image.open(p)
    # Preserve relative brightness for all four 0–4095 DN acquisitions.
    im = (
        raw.convert("I")
        .point(lambda x: x * (255 / 4095))
        .convert("L")
        .resize((255, 255))
    )
    x = 23 + i * 312
    d.rounded_rectangle((x, 112, x + 298, 459), radius=12, fill="white")
    out.paste(im, (x + 21, 126))
    d.text((x + 15, 391), title, font=face(21, True), fill="#17383e")
    cx, cy = r["ring_center_px"]
    d.text(
        (x + 16, 428), f"Center ({cx:.1f}, {cy:.1f}) px", font=face(16), fill="#456269"
    )
out.save(F / "inspection.jpg", quality=94)
