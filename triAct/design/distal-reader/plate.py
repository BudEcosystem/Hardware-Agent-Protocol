"""Compose the two CAD photographs and true rendered optical crops at their neutral drive pose."""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
import cv2
import numpy as np

P = Path(__file__).resolve().parent / "review"
reg = "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"
bold = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"


def font(n, weight=False):
    return ImageFont.truetype(bold if weight else reg, n)


bg = "#f6f4ed"
ink = "#172f31"
muted = "#465d5d"
rule = "#b9c9c4"
teal = "#187269"
out = Image.new("RGB", (1800, 1380), bg)
draw = ImageDraw.Draw(out)
draw.text((65, 30), "Independent optical readback", fill=ink, font=font(55, True))
draw.text(
    (68, 113),
    "Two removable cameras read the factory controls on the assembled dry workstation.",
    fill=muted,
    font=font(27),
)
for i, (st, title, desc, value) in enumerate(
    (
        (
            "iris",
            "AX07    Aperture iris",
            "Spring flag on the factory lever · reference follows condenser height",
            "Lever  +0.006°",
        ),
        (
            "beam",
            "AX08    Optical path selector",
            "Formed flag on the factory shaft · reference on the photo arm",
            "Rod extension  3.341 mm",
        ),
    )
):
    x = 64 + i * 868
    W = 806
    draw.line((x, 180, x + W, 180), fill=rule, width=2)
    draw.text((x, 195), title, fill=ink, font=font(33, True))
    draw.text((x, 254), desc, fill=muted, font=font(20))
    photo = (
        Image.open(P / f"{st}-assembly.png")
        .convert("RGB")
        .resize((W, 596), Image.Resampling.LANCZOS)
    )
    out.paste(photo, (x, 306))
    im = Image.open(P / f"{st}-camera-1.jpg").convert("RGB")
    arr = np.asarray(im)
    det = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    )
    cs, ids, _ = det.detectMarkers(cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY))
    pts = np.concatenate(cs).reshape(-1, 2)
    left, t = pts.min(0)
    r, b = pts.max(0)
    # Keep the whole mark set; composite cutout centres do not imply an instrument ROI.
    cw = max(r - left + 210, (b - t + 185) * W / 290)
    half = np.array((cw, cw * 290 / W)) / 2
    mid = (np.array([left, t]) + np.array([r, b])) / 2
    a, b = np.maximum(0, np.floor(mid - half)).astype(int)
    c, d = np.minimum(im.size, np.ceil(mid + half)).astype(int)
    frame = ImageOps.fit(
        im.crop((a, b, c, d)), (W, 290), method=Image.Resampling.LANCZOS
    )
    out.paste(frame, (x, 952))
    draw.text((x, 910), "ACTUAL NATIVE CAMERA CROP", fill=teal, font=font(18, True))
    draw.text((x, 1251), value, fill=ink, font=font(27, True))
    draw.text(
        (x, 1302),
        "Four decoded 4 mm ArUco marks · 3264 × 2448 source",
        fill=muted,
        font=font(20),
    )
out.save(P / "Distal reader assemblies.jpg", quality=94, subsampling=0)
