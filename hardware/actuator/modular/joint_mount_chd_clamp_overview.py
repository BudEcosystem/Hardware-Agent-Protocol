"""Contact sheet of the fitted mechanical assembly and microscope reader PCB."""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).parent / "generated/post-mount"
OUT = ROOT / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
FONT = Path("/usr/share/fonts/truetype/dejavu")


def run():
    sheet = Image.new("RGB", (1760, 1334), "#f4f5f1")
    draw = ImageDraw.Draw(sheet)

    def font(size, bold=False):
        return ImageFont.truetype(
            str(FONT / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size
        )

    draw.text(
        (48, 32),
        "TriAct   /   CHD-20 microscope arm",
        fill="#18363b",
        font=font(46, True),
    )
    draw.text(
        (49, 101),
        "4 identical rotary joints    ·    2 straight links    ·    5 elbows    ·    275 mechanical pieces",
        fill="#38565a",
        font=font(24),
    )
    panels = [
        (OUT / "installed-arm.png", "Installed four-axis arm"),
        (OUT / "exploded-arm.png", "Indexed module seams and pickup socket"),
        (OUT / "installed-joint.png", "CHD-20 joint and removable power clamp"),
        (ROOT / "review/reader-panel.png", "Four-knob reader PCB"),
    ]
    for i, (path, title) in enumerate(panels):
        x, y = 48 + (i % 2) * 846, 171 + (i // 2) * 567
        im = Image.open(path).convert("RGBA")
        matte = Image.new("RGBA", im.size, "#526268")
        matte.alpha_composite(im)
        fitted = ImageOps.contain(
            matte.convert("RGB"), (815, 477), Image.Resampling.LANCZOS
        )
        sheet.paste(Image.new("RGB", (815, 477), "#526268"), (x, y))
        sheet.paste(
            fitted, (x + (815 - fitted.width) // 2, y + (477 - fitted.height) // 2)
        )
        draw.text((x, y + 491), title, fill="#18363b", font=font(25, True))
    sheet.save(OUT / "current-design.jpg", quality=93, optimize=True)


if __name__ == "__main__":
    run()
