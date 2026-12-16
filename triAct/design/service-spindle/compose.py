"""Compose the annotated service plate from the two Blender views without resampling CAD."""

from pathlib import Path
import sys
from PIL import Image, ImageDraw, ImageFont

p = Path(sys.argv[1])
dest = Path(__file__).resolve().parent / "review/service-stack.png"
W, H = 1780, 1140
base = Image.new("RGB", (W, H), (244, 246, 243))
d = ImageDraw.Draw(base)
fonts = Path("/usr/share/fonts/truetype/dejavu")


def txt(x, y, text, size, bold=False, color=(32, 52, 53)):
    f = ImageFont.truetype(
        str(fonts / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size
    )
    d.text((x, y), text, font=f, fill=color)


def place(name, pos, size):
    a = Image.open(p / (name + ".png")).convert("RGBA")
    bound = a.getchannel("A").getbbox()
    a = a.crop(bound)
    a.thumbnail(size, Image.Resampling.LANCZOS)
    x = pos[0] + (size[0] - a.width) // 2
    y = pos[1] + (size[1] - a.height) // 2
    base.paste(a, (x, y), a)


txt(64, 39, "Common rotary cartridge", 56, True)
txt(
    68,
    119,
    "Service spindle, matched bearing supports and active controller",
    28,
    color=(61, 93, 90),
)
d.line((68, 184, 1710, 184), fill=(172, 192, 185), width=2)
d.line((977, 230, 977, 1017), fill=(200, 212, 206), width=2)
txt(67, 213, "Transmission", 31, True)
txt(70, 266, "Working gear and clutch phase", 21, color=(65, 95, 90))
txt(1030, 213, "Service stack", 31, True)
txt(1033, 266, "Layers lifted along the spindle axis", 21, color=(65, 95, 90))
place("working", (60, 316), (860, 600))
place("layers", (1007, 320), (676, 650))
txt(67, 938, "Bronze 45T idler and three driving dogs", 24, True)
txt(69, 981, "The fork raises the sliding collar 2.35 mm for manual control.", 20)
txt(1030, 987, "Handwheel, upper bearing, PCB and lower bridge", 20)
d.line((68, 1052, 1710, 1052), fill=(172, 192, 185), width=2)
txt(
    69,
    1073,
    "Machined parts shown at nominal dimensions. Shell and selected neighbouring parts removed for visibility.",
    21,
    color=(65, 90, 87),
)
base.save(dest, optimize=True)
