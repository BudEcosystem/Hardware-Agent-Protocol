"""Lay out the Blender renders as a product review. Requires ReportLab and Pillow."""

from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

BASE = Path(__file__).resolve().parent / "review"
HUB = BASE.parent / "hub-chassis" / "review"
DOCK = BASE.parent / "reader-dock" / "review"
COVER = BASE.parent / "loader-cover" / "review"
HARNESS = BASE.parent / "objective-harness" / "review"
CARRIER = BASE.parent / "objective-carrier" / "review"
W, H = 960, 600
DARK = "#192825"
PAPER = "#F3F2EB"
MOSS = "#52645D"
MINT = "#B6D6C6"
INK = "#18211F"
WHITE = "#FCFBF4"
FONT = "Helvetica"
BOLD = "Helvetica-Bold"


def color(hex_value):
    return HexColor(hex_value)


def rect(c, x, y, w, h, paint):
    c.setFillColor(color(paint))
    c.rect(x, y, w, h, stroke=0, fill=1)


def txt(c, x, y, value, size=12, paint=INK, font=FONT):
    c.setFillColor(color(paint))
    c.setFont(font, size)
    c.drawString(x, y, value)


def wrap(c, x, y, value, w, size=13, leading=19, paint=MOSS):
    words = value.split()
    line = ""
    for word in words:
        next_line = (line + " " + word).strip()
        if line and stringWidth(next_line, FONT, size) > w:
            txt(c, x, y, line, size, paint)
            y -= leading
            line = word
        else:
            line = next_line
    txt(c, x, y, line, size, paint)
    return y - leading


def top(c, title):
    rect(c, 0, 0, W, H, PAPER)
    txt(c, 32, 561, "TriAct", 20, INK, BOLD)
    txt(c, 121, 564, title, 11, MOSS)
    c.setStrokeColor(color("#BEC6BD"))
    c.line(32, 548, W - 32, 548)


def footer(c, n, caption):
    c.setStrokeColor(color("#B7C2B8"))
    c.line(32, 39, W - 32, 39)
    txt(c, 32, 21, caption, 9, MOSS)
    c.setFont(FONT, 10)
    c.drawRightString(W - 32, 20, f"{n} / 6")


def photo(c, name, x, y, w, h, alpha=False, fit="cover"):
    path = name if isinstance(name, Path) else next(BASE.glob(name + "-*.png"))
    im = Image.open(path)
    if alpha:
        im = im.crop(im.getchannel("A").getbbox())
        ratio = min(w / im.width, h / im.height)
        dw, dh = im.width * ratio, im.height * ratio
        c.drawImage(
            ImageReader(im), x + (w - dw) / 2, y + (h - dh) / 2, dw, dh, mask="auto"
        )
        return
    im = im.convert("RGB")
    r = (max if fit == "cover" else min)(w / im.width, h / im.height)
    dw, dh = im.width * r, im.height * r
    stream = BytesIO()
    im.save(stream, "JPEG", quality=90, subsampling=0)
    stream.seek(0)
    c.saveState()
    clip = c.beginPath()
    clip.rect(x, y, w, h)
    c.clipPath(clip, stroke=0)
    c.drawImage(ImageReader(stream), x + (w - dw) / 2, y + (h - dh) / 2, dw, dh)
    c.restoreState()


def sub(c, x, y, title, body, width):
    txt(c, x, y, title, 14, INK, BOLD)
    return wrap(c, x, y - 21, body, width, 12.2, 17.2)


def main():
    web = BASE / "web"
    web.mkdir(exist_ok=True)
    images = {p.stem: p for p in sorted(BASE.glob("[0-9][0-9]-*.png"))}
    images.update(
        {
            "02-installed-workstation": HARNESS / "operator-overview.png",
            "06-hub-connections": HUB / "02-interfaces.jpg",
            "11-hub-service": HUB / "03-open-service.jpg",
            "12-hub-controls": HUB / "01-operator.jpg",
            "13-loader-service": COVER / "service-deck.png",
            "14-reader-release": DOCK / "released-register.png",
            "15-objective-reader": CARRIER / "open.png",
            "16-objective-wiring": HARNESS / "fork-harness-detail.png",
        }
    )
    for name, png in images.items():
        with Image.open(png) as im:
            im.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            im.save(web / (name + ".webp"), format="WEBP", quality=88, method=6)
    films = [BASE / "slide-exchange.mp4", BASE / "manual-takeover.mp4"]
    if all(p.is_file() for p in films):
        with ZipFile(
            BASE / "TriAct-web-assets.zip", "w", compression=ZIP_STORED
        ) as bundle:
            for asset in [*sorted(web.glob("*.webp")), *films]:
                bundle.write(asset, asset.name)
    c = canvas.Canvas(
        str(BASE / "TriAct-design-review.pdf"), pagesize=(W, H), pageCompression=1
    )
    c.setTitle("TriAct_Micro_AF | Microscope retrofit design review")
    c.setAuthor("TriAct · Bud HMS")
    c.linearGradient(0, 0, W, H, [color("#13231F"), color("#384A43")], extend=True)
    txt(c, 40, 550, "TriAct", 26, WHITE, BOLD)
    txt(c, 138, 553, "INDUSTRIAL DESIGN REVIEW", 10, MINT)
    txt(c, 38, 330, "Microscope", 64, WHITE, BOLD)
    txt(c, 38, 259, "retrofit", 64, WHITE, BOLD)
    wrap(
        c,
        41,
        202,
        "A family of stay-mounted drives for agent-operated microscopy.",
        375,
        21,
        28,
        MINT,
    )
    photo(c, "03", 491, 59, 426, 474, alpha=True)
    c.setStrokeColor(color("#758B80"))
    c.line(40, 66, 431, 66)
    txt(c, 41, 41, "TriAct_Micro_AF    /    Gemko Labwell reference", 11, WHITE)
    c.showPage()

    top(c, "Workstation")
    txt(c, 32, 494, "The Gemko workstation", 35, INK, BOLD)
    photo(c, HARNESS / "operator-overview.png", 32, 113, 610, 362, fit="contain")
    x = 666
    sub(
        c,
        x,
        447,
        "Nine rotary drives",
        "Identical powered cartridges stay at coarse and fine focus, X and Y, the nosepiece, dimmer, condenser height, iris and camera-path selector.",
        262,
    )
    sub(
        c,
        x,
        315,
        "Objective reader on the hub",
        "Five optical sensors share a sleeved cable run to the hub. A removable printed lid gives access to each keyed plug.",
        262,
    )
    sub(
        c,
        x,
        193,
        "Six-slide loader",
        "The label camera reads each slide from the loader upright. The loader cable follows a removable guide behind the stand.",
        262,
    )
    dimensions = json.loads((HARNESS / "fit.json").read_text())["seated_envelope_mm"]["dimensions_xyz"]
    span = " × ".join(str(round(size)) for size in dimensions)
    footer(
        c,
        2,
        f"As drawn with actuator cables seated and reader USB lead parked    {span} mm",
    )
    c.showPage()

    top(c, "Rotary assembly")
    txt(c, 32, 493, "A common drive, from knob to handwheel", 34, INK, BOLD)
    photo(c, "04", 32, 211, 552, 250)
    photo(c, "08", 594, 211, 334, 250)
    sub(
        c,
        32,
        179,
        "Adapt the contact surface",
        "A replaceable ribbed cuff grips the knob. The extended coarse cup clears the concentric fine knob. A slotted stay carries reaction torque into a fixed mount.",
        285,
    )
    sub(
        c,
        339,
        179,
        "Drive the output shaft",
        "An offset motor turns a 17-tooth pinion and 45-tooth output gear. Motor sizing depends on measured breakaway torque and allowable force at each control.",
        277,
    )
    sub(
        c,
        642,
        179,
        "Give the operator the wheel",
        "The selector lifts the clutch so the handwheel can turn the cup. Reach the fine-focus wheel from the right. Stage hardware obstructs a straight reach from the front.",
        280,
    )
    footer(
        c,
        3,
        "The cutaway study covers one aligned disengagement, hand turn and re-engagement cycle.",
    )
    c.showPage()

    top(c, "Interchangeable fittings")
    txt(c, 32, 493, "Fit the drive to another microscope", 34, INK, BOLD)
    photo(c, "10", 32, 125, 558, 337)
    txt(
        c,
        32,
        101,
        "The coarse cup and its removable cuff are shown separately on the right.",
        10,
        MOSS,
    )
    x = 615
    sub(
        c,
        x,
        440,
        "One cuff in each cup",
        "Six separate soft pads become one ribbed cuff. A molded bead and splines locate it in the cup. All three cup sizes share the hex drive and captive fork.",
        313,
    )
    sub(
        c,
        x,
        300,
        "The loading direction changes",
        "The Olympus CX23T takes slides from the front. Its recommended 76 × 26 mm glass exceeds this cassette’s retained length by 0.38 mm and leaves zero side clearance.",
        313,
    )
    sub(
        c,
        x,
        166,
        "The calibration travels with the stand",
        "A nominal 10 µm focus step takes 18° at the Nikon Ei fine knob and 12° on the Leica DM750. Store the ratio and mounting side with the axis.",
        313,
    )
    source_x = 32
    for label, url in [
        (
            "CX23T instructions",
            "https://adobeassets.evidentscientific.com/content/dam/mis/cx23/manuals/AX9474_06_CX23T_E_Inst.pdf",
        ),
        (
            "Nikon Ei specifications",
            "https://www.microscope.healthcare.nikon.com/products/upright-microscopes/ei/specifications",
        ),
        (
            "Leica DM750 specifications",
            "https://downloads.leica-microsystems.com/DM750/Brochure%20or%20Flyer/Leica_DM500_DM750_brochure_EN.pdf#page=10",
        ),
    ]:
        width = stringWidth(label, FONT, 9)
        txt(c, source_x, 64, label, 9, MOSS)
        c.linkURL(url, (source_x, 61, source_x + width, 75), relative=0)
        source_x += width + 18
    footer(
        c,
        4,
        "Comparison from manufacturer manuals and nominal Blender geometry. The three comparison stands await physical fitting.",
    )
    c.showPage()

    top(c, "Slide exchange")
    txt(c, 32, 493, "From stage to cassette and back", 34, INK, BOLD)
    photo(c, DOCK / "docked-reader.png", 32, 135, 563, 328, fit="contain")
    x = 620
    sub(
        c,
        x,
        438,
        "Hold the label end",
        "Two jaws hold the label end. A small stage-mounted drive opens the spring holder independently so the gripper arm can travel above the stage.",
        301,
    )
    sub(
        c,
        x,
        338,
        "Withdraw, then cross",
        "The carriage withdraws 174 mm before crossing to the cassette. The lift indexes at 7.5 mm intervals. A retaining comb secures stored slides and opens for transfer.",
        301,
    )
    sub(
        c,
        x,
        217,
        "Identify the loaded glass",
        "The holder closes before the jaws open. The carriage withdraws so the fixed camera can read the code on the glass. Grip force, glare and seating repeatability need bench measurements.",
        301,
    )
    footer(
        c,
        5,
        "Open frame 350 of Harnessed-workstation.blend to inspect the seated slide with the carriage withdrawn.",
    )
    c.showPage()

    top(c, "Agent operation")
    txt(c, 32, 493, "From a requested field to a recorded image", 31, INK, BOLD)
    photo(c, HUB / "02-interfaces.jpg", 32, 215, 403, 240, fit="contain")
    sub(
        c,
        32,
        183,
        "Bench controls",
        "One rear plug carries eight rotary channels and both focus limits. The loader has a separate connection. The camera sends raw images directly to the host over USB.",
        403,
    )
    x = 470
    sub(
        c,
        x,
        441,
        "Compare two marked slides",
        "The agent found each glass in a simulated cassette, selected a lens that showed both rings, measured their spacing from the ruling and returned each glass to its shelf.",
        449,
    )
    sub(
        c,
        x,
        335,
        "Verify the objective",
        "An independent reader identifies the dry objective before and after exposure. The controller withholds the image when the lens changes or leaves its seat, and saves the evidence.",
        449,
    )
    sub(
        c,
        x,
        225,
        "Physical qualification",
        "Measure actual knob torque, printed fit, stopping travel and temperature. Verify optical repeatability, slide transfers and calibration on the fitted Gemko.",
        449,
    )
    footer(
        c,
        6,
        "Design review model. The new retrofit has geometric motion studies and awaits physical qualification.",
    )
    c.showPage()
    c.save()


if __name__ == "__main__":
    main()
