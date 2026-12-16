"""Export the operator photograph for the website and a sheet of installed details."""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent / "review"
FONTS = Path("/usr/share/fonts/truetype/noto")


def font(size, bold=False):
    return ImageFont.truetype(
        str(FONTS / f"NotoSans-{'Bold' if bold else 'Regular'}.ttf"), size
    )


def main():
    with Image.open(ROOT / "Linked-workstation.png") as original:
        website = original.convert("RGB")
        website.thumbnail((1600, 960), Image.Resampling.LANCZOS)
        website.save(ROOT / "Workstation.webp", quality=89, method=6)
    items = (
        (
            "Rear-iris-crank",
            "Iris drive",
            "The common cup turns the crank and the cable core.",
        ),
        (
            "Front-iris-link",
            "Iris lever",
            "The front link follows the condenser as its height changes.",
        ),
        (
            "Camera-selector",
            "Camera / eyepieces",
            "The guided yoke pushes or pulls the original selector.",
        ),
        (
            "Condenser-stay",
            "Condenser mount",
            "A short stay leaves the coarse-focus wheel free to turn.",
        ),
    )
    sheet = Image.new("RGB", (1552, 1360), "#f6f6f2")
    draw = ImageDraw.Draw(sheet)
    draw.text(
        (44, 22), "The four fitted interfaces", font=font(42, True), fill="#20322f"
    )
    draw.text(
        (44, 88), "Installed on the Gemko workstation", font=font(23), fill="#53655e"
    )
    for i, (key, title, body) in enumerate(items):
        x = 44 + (i % 2) * 743
        y = 146 + (i // 2) * 603
        with Image.open(ROOT / "Details" / (key + ".png")) as photo:
            image = photo.convert("RGB")
            # Uniform scale, crop only the upper/lower edges of the 4:3 camera frame.
            resized = image.resize(
                (718, round(image.height * 718 / image.width)), Image.Resampling.LANCZOS
            )
            top = (resized.height - 496) // 2
            sheet.paste(resized.crop((0, top, 718, top + 496)), (x, y))
        draw.text((x, y + 501), title, font=font(29, True), fill="#20322f")
        draw.text((x, y + 550), body, font=font(21), fill="#415753")
    sheet.save(ROOT / "Fitted-controls.webp", quality=93, method=6)


if __name__ == "__main__":
    main()
