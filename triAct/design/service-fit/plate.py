from pathlib import Path
import sys
from PIL import Image, ImageDraw, ImageFont

p = Path(sys.argv[1])
out = Path(__file__).resolve().parent / "review/Low-play-service-views.png"
im = Image.new("RGB", (1760, 1110), (246, 247, 244))
d = ImageDraw.Draw(im)


def label(x, y, t, size, bold=False, col=(37, 52, 52)):
    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans"
        + ("-Bold" if bold else "")
        + ".ttf",
        size,
    )
    d.text((x, y), t, font=font, fill=col)


def view(n, x, y, w, h):
    a = Image.open(p / (n + ".png")).convert("RGBA")
    a = a.crop(a.getchannel("A").getbbox())
    a.thumbnail((w, h), Image.Resampling.LANCZOS)
    im.paste(a, (x + (w - a.width) // 2, y + (h - a.height) // 2), a)


label(58, 35, "Low-play rotary cartridge", 53, True)
label(
    60,
    113,
    "Machined drive interfaces and removable controller stack",
    27,
    col=(60, 100, 94),
)
d.line((60, 175, 1700, 175), fill=(168, 189, 180), width=2)
label(60, 205, "Drive dogs and opposed flats", 28, True)
label(975, 205, "Controller and upper bearing", 28, True)
view("coupling", 46, 279, 830, 636)
view("stack", 957, 285, 697, 625)
label(63, 940, "3.87° nominal 45T-to-cup reversal", 23, True)
label(63, 980, "Collar lifted 4.50 mm for inspection. Operating stroke is 2.35 mm.", 18)
label(974, 940, "0.69 mm MCU-to-bridge clearance", 23, True)
label(974, 980, "The handwheel and upper bearing come off before the board.", 18)
d.line((60, 1039, 1700, 1039), fill=(168, 189, 180), width=2)
label(
    60,
    1054,
    "Both views show the saved cartridge with selected surrounding parts removed for visibility.",
    18,
    col=(67, 92, 88),
)
im.save(out, optimize=True)
