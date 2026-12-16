"""Build the visual review and editable handoff from the generated CAD and KiCad views."""

import csv
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

M = Path(__file__).resolve().parent
B = M / "generated/post-mount"
F = B / "dynamic-loads/power/brake-faults"
C = F / "coupon"
V = B / "review"
E = M / "workcell/electronics"
ROOT = M.parents[2]
WD = B / "chd-20/simulation/13000/engaged-stops/independent-watchdog"
ROOT_HARNESS = B / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp/cable-spans/root"
CABINET = ROOT_HARNESS / "cabinet"
SHEETS = {
    "Installed CHD build": CABINET / "guided/roboflex-25469/installed-hardware/installed-bom.csv",
    "CHD HELU 25469 harness": CABINET / "guided/roboflex-25469/bom.csv",
    "CHD cabinet terminal bank": CABINET / "guided/cabinet-terminals/bom.csv",
    "CHD cabinet wire schedule": CABINET / "guided/cabinet-terminals/wire-schedule.csv",
    "CHD cabinet feedthrough": CABINET / "feedthrough-bom.csv",
    "CHD cabinet bend support": CABINET / "guided/support-bom.csv",
    "CHD cabinet cable lengths": CABINET / "guided/branch-allocations.csv",
    "Pickup arm": B / "configured-bom.csv",
    "Six-axis alternative": B / "six-axis/bom.csv",
    "Per primitive": M / "bom.csv",
    "Workcell configurations": M / "workcell/bom.csv",
    "Reader PCB": E / "bom.csv",
    "Drive power": B / "dynamic-loads/power/bom.csv",
    "Brake test fixture": C / "bench-bom.csv",
    "Station socket guides": B / "positioning/station-guide/bom.csv",
    "Wrist proof fixture": C / "wrist-proof/bom.csv",
    "CHD angle and load fixture": B / "chd-20/metrology/bom.csv",
    "CHD bench mounting": B / "chd-20/foundation/installation-bom.csv",
    "CHD clock guard PCB": WD / "electronics/bom.csv",
    "CHD electrical installation": B / "chd-20/metrology/nmotion-host/installation-bom.csv",
    "CHD-25 six-axis arm": B / "chd-25/six-axis-bom.csv",
    "CHD six-axis arm": B / "chd-20/arrangement-screen/six-axis-bom.csv",
    "CHD-20 power branches": ROOT_HARNESS / "power-branch-bom.csv",
    "CHD-20 with post clamps": B / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp/configured-arm-bom.csv",
    "CHD pickup alternative": B / "chd-20/configured-arm-bom.csv",
    "Bearing tilt equipment": B / "chd-20/bearing-loads/tilt-bench/bench-equipment.csv",
    "Guide load fixture": B / "chd-20/bearing-loads/guide-calibration/bench-bom.csv",
}
INK = "#17383e"
MUTED = "#466369"
BG = "#edf2f0"
WHITE = "#ffffff"
FONT = Path("/usr/share/fonts/truetype/dejavu")
CAPTIONS = [
    (
        "pickup-arm",
        "Four-axis pickup arm",
        "Assembled at the focus knob",
        "4 rotary joints, 2 straight links and 5 elbows. The pose comes from the recorded HMS inspection.",
    ),
    (
        "exploded-arm",
        "Arm assembly",
        "All 10 modular connections",
        "The 11 modules are separated by 70 mm at each seam for visibility. Each seam takes four screws and four washers.",
    ),
    (
        "exploded-joint",
        "Rotary primitive",
        "One joint, exploded along its axis",
        "Rear plate, standoffs, mount ring, braked drive, rotating output adapter and joining hardware.",
    ),
    (
        "reader-panel",
        "Microscope reader PCB",
        "Populated connector side",
        "Four pairs of six-pin JST PH and XH headers route the focus, X, Y and light signals on the 100 x 40 mm panel.",
    ),
    (
        "reader-bottom",
        "Reader PCB underside",
        "Solder side",
        "The board and through-hole pins are rendered directly from the reader-panel KiCad project.",
    ),
    (
        "six-axis",
        "Six-axis alternative",
        "Same three module types",
        "The structural STEP contains 226 solids. Intermodule joining hardware is specified in the separate configuration BOM.",
    ),
    (
        "brake-coupon",
        "Output clamp test fixture",
        "Restrained joint, separate bench article",
        "58 solids. Two yokes clamp four lining faces against the integral output rotor. The manual fixture is for torque and play measurements.",
    ),
]


def font(size, bold=False):
    return ImageFont.truetype(
        str(FONT / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size
    )


def source(name):
    im = Image.open(V / (name + ".png")).convert("RGBA")
    box = im.getchannel("A").getbbox()
    return im.crop(box)


def place(sheet, im, box):
    x, y, w, h = box
    scale = min(w / im.width, h / im.height)
    im = im.resize(
        (round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS
    )
    sheet.paste(im, (int(x + (w - im.width) / 2), int(y + (h - im.height) / 2)), im)


def sheet_header(title, subtitle, size):
    im = Image.new("RGB", size, BG)
    d = ImageDraw.Draw(im)
    d.text(
        (42, 25),
        "BUD  /  TRIACT     •     TA90-A   /   POST-MOUNT-1",
        font=font(16, True),
        fill=MUTED,
    )
    d.text((40, 57), title, font=font(44, True), fill=INK)
    d.text((43, 119), subtitle, font=font(21), fill=MUTED)
    return im, d


def contact_sheets():
    sheet, d = sheet_header(
        "Arm assembly and electronics",
        "Microscope pickup configuration   •   CAD and KiCad renders",
        (1460, 1230),
    )
    for i, (img, title, sub, _) in enumerate(CAPTIONS[:4]):
        x, y = 38 + (i % 2) * 698, 174 + (i // 2) * 513
        d.rounded_rectangle((x, y, x + 680, y + 492), radius=14, fill=WHITE)
        place(sheet, source(img), (x + 25, y + 15, 630, 382))
        d.text((x + 25, y + 400), title, font=font(28, True), fill=INK)
        d.text((x + 25, y + 445), sub, font=font(20), fill=MUTED)
    sheet.save(V / "current-design.jpg", quality=94)
    inventory = json.loads((V / "print-inventory.json").read_text())
    sheet, d = sheet_header(
        "Printable fit models",
        "Dimensions in mm   •   Each view is scaled independently   •   Quantities apply to one arm or one test fixture",
        (1600, 1455),
    )
    for i, row in enumerate(inventory):
        stem = Path(row["file"]).with_suffix("").as_posix()
        coupon = stem.startswith("coupon/")
        idx = i if not coupon else i - 7
        x = 39 + (idx % 4) * 384
        y = 203 + (idx // 4) * 377 if not coupon else 1040
        d.rounded_rectangle((x, y, x + 368, y + 344), radius=12, fill=WHITE)
        place(
            sheet, source("part-" + stem.replace("/", "-")), (x + 16, y + 12, 336, 229)
        )
        name = stem.split("/")[-1].replace("-", " ").capitalize()
        d.text((x + 17, y + 242), name, font=font(22, True), fill=INK)
        dims = " × ".join(f"{n:.1f}" for n in row["dimensions_mm"])
        d.text((x + 18, y + 280), dims + " mm", font=font(17), fill=MUTED)
        d.text(
            (x + 18, y + 308),
            f"{row['qty']} per " + ("fixture" if coupon else "pickup arm"),
            font=font(16),
            fill=MUTED,
        )
    d.text((43, 165), "PICKUP ARM", font=font(18, True), fill=INK)
    d.text((43, 992), "RESTRAINED BRAKE TEST FIXTURE", font=font(18, True), fill=INK)
    sheet.save(V / "printable-parts.jpg", quality=94)


def rows(path):
    with path.open(newline="") as f:
        return list(csv.reader(f))


def workbook():
    wb = Workbook()
    wb.remove(wb.active)
    for title, path in SHEETS.items():
        sh = wb.create_sheet(title)
        data = rows(path)
        for index, r in enumerate(data):
            values = [int(x) if x.isdigit() else x for x in r]
            if title == "Installed CHD build" and index:
                values[2] = float(r[2]) if "." in r[2] else int(r[2])
            sh.append(values)
        widths = []
        for i in range(len(data[0])):
            longest = max(len(r[i]) for r in data)
            width = min(72, max(min(28, len(data[0][i]) + 3), min(longest + 2, 50), 9))
            widths.append(width)
            sh.column_dimensions[get_column_letter(i + 1)].width = width
        for ri, r in enumerate(sh, 1):
            sh.row_dimensions[ri].height = (
                32
                if ri == 1
                else max(
                    34,
                    16
                    * max(
                        math.ceil(
                            len(str(c.value or "")) / (widths[c.column - 1] * 0.82)
                        )
                        for c in r
                    )
                    + 8,
                )
            )
            for c in r:
                c.alignment = Alignment(vertical="center", wrap_text=True)
                if ri == 1:
                    c.fill = PatternFill("solid", fgColor="21484D")
                    c.font = Font(bold=True, color="FFFFFF")
                elif ri % 2 == 0:
                    c.fill = PatternFill("solid", fgColor="EFF5F3")
        sh.freeze_panes = "D2" if data[0][0] == "Assembly ID" else "B2"
        sh.auto_filter.ref = sh.dimensions
    wb.save(V / "current-bom.xlsx")
    check = load_workbook(V / "current-bom.xlsx", read_only=True)
    assert {s.title: s.max_row for s in check} == {
        k: len(rows(v)) for k, v in SHEETS.items()
    }
    check.close()


def page_header(c, name, sub):
    c.setFillColor(HexColor(INK))
    c.setFont("Helvetica", 10)
    c.drawString(40, 659, "BUD   /   TRIACT     |     TA90-A   /   POST-MOUNT-1")
    c.setFont("Helvetica-Bold", 28)
    c.drawString(39, 611, name)
    c.setFillColor(HexColor(MUTED))
    c.setFont("Helvetica", 13)
    c.drawString(40, 583, sub)


def image_page(c, im):
    c.drawImage(
        ImageReader(im),
        45,
        70,
        width=810,
        height=485,
        preserveAspectRatio=True,
        anchor="c",
        mask="auto",
    )


def design_pdf():
    with TemporaryDirectory() as tmp:
        p = Path(tmp) / "views.pdf"
        c = canvas.Canvas(str(p), pagesize=(900, 690))
        names = []
        for img, title, sub, detail in CAPTIONS:
            names.append(title)
            page_header(c, title, sub)
            image_page(c, source(img))
            c.setFont("Helvetica", 11)
            c.drawString(40, 37, detail)
            c.showPage()
        names.append("Configured structural BOM")
        page_header(
            c, names[-1], "234 pieces plus 8 installation-selected mounting stations"
        )
        c.setFont("Helvetica-Bold", 11)
        c.drawString(46, 544, "Item")
        c.drawString(310, 544, "Qty")
        c.drawString(365, 544, "Design basis")
        for i, r in enumerate(rows(SHEETS["Pickup arm"])[1:]):
            y = 518 - i * 27
            if i % 2 == 0:
                c.setFillColor(HexColor(BG))
                c.rect(39, y - 8, 823, 25, stroke=0, fill=1)
            c.setFillColor(HexColor(INK))
            c.setFont("Helvetica", 11)
            c.drawString(46, y, r[2])
            c.drawRightString(333, y, r[3])
            txt = r[4].replace("Ø", "dia. ")
            c.setFont(
                "Helvetica", 9 if c.stringWidth(txt, "Helvetica", 10) > 485 else 10
            )
            c.drawString(365, y, txt)
        c.setFont("Helvetica", 11)
        c.drawString(
            40,
            36,
            "The companion workbook includes procurement conditions, the six-axis BOM, workcell configurations, PCB, drive power and test fixture.",
        )
        c.showPage()
        names.append("STL fit models")
        page_header(
            c,
            names[-1],
            "Seven arm geometries and four separate fixture geometries. Print the dimensional models at 1:1 in millimetres.",
        )
        image_page(c, Image.open(V / "printable-parts.jpg"))
        c.showPage()
        c.save()
        writer = PdfWriter()
        writer.append(p, import_outline=False)
        for i, n in enumerate(names):
            writer.add_outline_item(title=n, page_number=i)
        for p, title in [
            (V / "reader-routing.pdf", "Reader board routing"),
            (V / "reader-schematic.pdf", "Reader schematic"),
            (
                M / "generated/interface-inspection.pdf",
                "Three-primitive mechanical interface",
            ),
            (B / "dynamic-loads/power/reserve-panel.pdf", "Pickup cabinet power"),
            (B / "mount-inspection.pdf", "Joint mount dimensioned drawing"),
            (B / "chd-25/design-review.pdf", "CHD-25 fitted joint, assembly, motion, preload and arrangement selection"),
            (B / "chd-20/arrangement-screen/arrangement-review.pdf", "CHD shaft torque and deflection across seven arrangements"),
            (B / "chd-20/foundation/mounting-review.pdf", "CHD bench mounting and stability"),
            (B / "chd-20/foundation/floor-support/floor-review.pdf", "Bench footprint, pad loading and floor friction"),
            (B / "chd-20/foundation/dynamic-mount-review.pdf", "CHD dynamic mounting loads"),
            (B / "chd-20/bearing-loads/bearing-review.pdf", "CHD output bearing loads and gravity tilt"),
            (B / "chd-20/bearing-loads/guide-calibration/guide-calibration.pdf", "Installed guide metrology and microscope tests"),
            (B / "chd-20/bearing-loads/force-direction/force-review.pdf", "Changing focus loads and live microscope inspections"),
            (B / "chd-20/bearing-loads/force-direction/inference-interval/interval-review.pdf", "Signed joint loads and microscope observations during inference"),
            (B / "chd-20/bearing-loads/tilt-bench/tilt-review.pdf", "Directional output-bearing bench and four-joint orientation"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/optical-review.pdf", "Four-knob inspections on the selected arm"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-review.pdf", "Additional recorded fields and measured detector sampling"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/field-identity.pdf", "Distinguishing camera-edge features and tracking the same specimen"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/readout-review.pdf", "Camera position measurements and six real-model inspections"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/marked-site/marked-site-review.pdf", "Revisiting a marked site through the microscope arm"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/marked-site/directional-return/directional-return-review.pdf", "Knob transmission and fitted-angle focus returns"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/marked-site/directional-return/registered-xy/lateral-review.pdf", "Registered stage returns on six recorded fields"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/marked-site/directional-return/registered-xy/integrated-review.pdf", "Native focus and parked field verification"),
            (B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/marked-site/directional-return/registered-xy/section-tracking/section-review.pdf", "Section-dependent image motion and three-shutter stage recovery"),
            (B / "chd-20/metrology/nmotion-host/interface-review.pdf", "CHD host interface and fieldbus timing screen"),
            (B / "chd-20/metrology/nmotion-host/sampled-reference/reference-review.pdf", "Sampled joint references and encoder-grid socket seating"),
            (B / "chd-20/metrology/nmotion-host/sampled-reference/rate-transfer/rate-review.pdf", "Paired microscope command rates and parked field identity"),
            (B / "chd-20/metrology/nmotion-host/sampled-reference/rate-transfer/fractional-installation/fractional-review.pdf", "Offset detector, downstream stage and empirical optical calibration"),
            (B / "chd-20/metrology/metrology-review.pdf", "CHD angle and load metrology"),
            (B / "chd-20/joint-review.pdf", "NAxis CHD-20-100 arm alternative"),
            (B / "chd-20/simulation/13000/visual-transfer/visual-review.pdf", "Image-guided specimen transfer"),
            (B / "chd-20/simulation/microscope-review.pdf", "CHD microscope results"),
            (B / "chd-20/simulation/13000/engaged-stops/stop-review.pdf", "CHD delayed stops"),
            (B / "chd-20/simulation/13000/engaged-stops/relay-stop-review.pdf", "CHD command age and measured host delays"),
            (B / "chd-20/simulation/13000/reversal/reversal-review.pdf", "CHD direction reversal and load-side feedback"),
            (WD / "watchdog-review.pdf", "CHD independent watchdog"),
            (WD / "electronics/schematic.pdf", "CHD watchdog interposer schematic"),
            (C / "output-clamp.pdf", "Output clamp bench drawing"),
            (
                B / "positioning/station-guide/guide-design.pdf",
                "Guided microscope station",
            ),
            (C / "wrist-proof/proof-fixture.pdf", "Reversible wrist proof fixture"),
            (
                F / "sampled-controller/controller-results.pdf",
                "Sampled stop controller results",
            ),
        ]:
            writer.append(p, outline_item=title)
        writer.write(V / "current-design.pdf")
        index = str(names.index("Configured structural BOM") + 1)
        subprocess.run(
            [
                "pdftoppm",
                "-f",
                index,
                "-l",
                index,
                "-scale-to",
                "1600",
                "-png",
                "-singlefile",
                str(V / "current-design.pdf"),
                str(V / "configured-bom"),
            ],
            check=True,
        )


def include_fixture_prints():
    archive = V / "print-fit-parts.zip"
    guide = B / "positioning/station-guide"
    wrist = C / "wrist-proof"
    extras = {
        "chd-25/stator-carrier-fit.stl": B / "chd-25/stator-carrier-fit.stl",
        "chd-25/rotor-adapter-fit.stl": B / "chd-25/rotor-adapter-fit.stl",
        "chd-25/print-readback.json": B / "chd-25/print-readback.json",
        "chd-25/bom.csv": B / "chd-25/bom.csv",
        "chd-20/guide-calibration/load-fork-fit.stl": B / "chd-20/bearing-loads/guide-calibration/load-fork-fit.stl",
        "chd-20/guide-calibration/gauge-mandrel-fit.stl": B / "chd-20/bearing-loads/guide-calibration/gauge-mandrel-fit.stl",
        "chd-20/stator-carrier-fit.stl": B / "chd-20/stator-carrier-fit.stl",
        "chd-20/rotor-adapter-fit.stl": B / "chd-20/rotor-adapter-fit.stl",
        "chd-20/foundation/scalloped-foot-fit.stl": B / "chd-20/foundation/scalloped-foot-fit.stl",
        "chd-20/foundation/support-plate-fit.stl": B / "chd-20/foundation/support-plate-fit.stl",
        "chd-20/foundation/installation-bom.csv": B / "chd-20/foundation/installation-bom.csv",
        "chd-20/metrology/cross-plate-fit.stl": B / "chd-20/metrology/cross-plate-fit.stl",
        "chd-20/metrology/load-clevis-fit.stl": B / "chd-20/metrology/load-clevis-fit.stl",
        "chd-20/metrology/bom.csv": B / "chd-20/metrology/bom.csv",
        "chd-20/bom.csv": B / "chd-20/bom.csv",
        "station-guide/yoke-fit.stl": guide / "yoke-fit.stl",
        "station-guide/liner-fit.stl": guide / "liner-fit.stl",
        "station-guide/bom.csv": guide / "bom.csv",
        "wrist-proof/lever-fit.stl": wrist / "lever-fit.stl",
        "wrist-proof/slug-fit.stl": wrist / "slug-fit.stl",
        "wrist-proof/bom.csv": wrist / "bom.csv",
    }
    clamp = B / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
    for name in ("carrier", "bracket", "end-cheek", "opposite-cheek", "spacer"):
        filename = name + "-fit.stl"
        source = CABINET if name == "carrier" else CABINET / "guided"
        extras["chd-20/cabinet/" + filename] = source / filename
    extras["chd-20/post-clamp/three-channel-bend-gauge.stl"] = ROOT_HARNESS / "three-channel-bend-gauge.stl"
    for name in ("bridge", "post-cap", "jacket-cap", "liner"):
        filename = name + "-fit.stl"
        extras["chd-20/post-clamp/" + filename] = clamp / filename
    for part in ("liner", "end-cheek", "spacer", "opposite-cheek"):
        name = part + "-fit.stl"
        extras["chd-20/cabinet/roboflex-25469/" + name] = CABINET / "guided/roboflex-25469" / name
    with TemporaryDirectory(dir=V) as temp:
        dest = Path(temp) / archive.name
        with ZipFile(archive) as old, ZipFile(dest, "w", ZIP_DEFLATED) as new:
            for name in old.namelist():
                if name not in extras:
                    new.writestr(name, old.read(name))
            for name, path in extras.items():
                new.write(path, name)
        with ZipFile(dest) as check:
            assert check.testzip() is None
        dest.replace(archive)


def bundle():
    from joint_mount_chd_design_sheets import render

    render()
    paths = [
        B / x
        for x in [
            "structure.step",
            "pickup-structure.blend",
            "layout.json",
            "joint.step",
            "mount-ring.step",
            "post-1.step",
            "mount-inspection.pdf",
            "six-axis/layout.json",
            "six-axis/approach.step",
            "six-axis/readback.json",
            "README.md",
            "structure-readback.json",
        ]
    ]
    paths.extend(
        C / x
        for x in [
            "mount.step",
            "rotor.step",
            "shoe.step",
            "yoke.step",
            "restrained-joint.step",
            "restrained-joint.blend",
            "output-clamp.pdf",
            "bench-targets.json",
        ]
    )
    paths.extend(SHEETS.values())
    paths.extend((M / "layouts").rglob("*.json"))
    paths.extend(M / n for n in (
        "kit.py",
        "rigid_tool.py",
        "cad.py",
        "arrangement_cad.py",
        "drawing.py",
        "reference/triAct-cup-drive.step",
        "generated/link.step",
        "generated/elbow.step",
        "workcell/direct_access/pickup_dimensions.py",
        "workcell/direct_access/bom.csv",
        "workcell/direct_access/README.md",
        "workcell/direct_access/mechanical/fit.json",
        "workcell/direct_access/mechanical/pickup.step",
        "workcell/direct_access/mechanical/arbor.step",
    ))
    paths.append(M / "generated/camera-wrist/base.step")
    for family in ("chd-20", "chd-25"):
        paths.extend(p for p in (B / family).rglob("*") if p.is_file())
    # Include local solver, metrology, driver and inspection dependencies as
    # editable sources. The simulation still runs in the HMS repository environment.
    paths.extend(M.glob("*.py"))
    paths.extend(p for p in (M / "workcell/gige").glob("*") if p.is_file())
    suite = M / "workcell/microscope_acceptance"
    paths.extend(suite / n for n in (
        "README.md", "installed_arm.py", "requirements.in", "requirements.txt", "workstation-assets.txt",
    ))
    paths.extend(M / n for n in (suite / "workstation-assets.txt").read_text().splitlines())
    # Preserve import paths and package data for the stand-alone microscope runner.
    for package in ("sdk/python/src/bhms", "simlab/src/simlab"):
        paths.extend(
            p for p in (ROOT / package).rglob("*")
            if p.is_file() and (p.suffix in {".py", ".json", ".xml", ".tmpl"} or p.name == "py.typed")
        )
    paths.extend((ROOT / "sdk/python/src/bhms/conformance/vectors").glob("*.json"))
    paths.extend((ROOT / "spec/bhms/schema").glob("*.json"))
    for module in ("workcell", "assembly_scan", "index_gauge"):
        paths.extend((M / module).rglob("*.py"))
    paths.extend((M / "generated/scanner-positioner/enrolled").glob("*.json"))
    paths.extend((M / "generated/scanner-carriage/resurvey/portal/enrolled").glob("*.json"))
    paths.extend(M / n for n in (
        "assembly_scan/scan_motion/reader.py",
        "assembly_scan/scan_motion/carriage_camera_installation.py",
        "assembly_scan/scan_motion/carriage_camera_release.py",
        "assembly_scan/scan_motion/carriage_bounds.py",
        "assembly_scan/scan_motion/supported_route.py",
        "assembly_scan/scan_motion/carriage_rail_survey.py",
        "assembly_scan/tracker_fixture.py",
        "seam_inventory.py",
        "joint_mount_socket_trial.py",
        "workcell/direct_access/pickup_trial.py",
        "twin.py",
    ))
    paths.extend(
        [
            M / "stiffness.py",
            M / "joint_mount_review_render.py",
            M / "test_joint_mount_chd.py",
            M / "test_joint_mount_chd_reversal.py",
            M / "test_joint_mount_chd_metrology.py",
            M / "test_joint_mount_chd_bearing.py",
            M / "test_joint_mount_chd_guide_bench.py",
            M / "test_joint_mount_chd_force_direction.py",
            M / "workcell/ollama_decision.py",
            M / "test_joint_mount_chd_visual.py",
            ROOT / "tests/test_io_transport.py",
            M / "workcell/direct_access/rack_bead_focus.py",
            M / "workcell/bead_volume.py",
            M / "workcell/recorded_trial.py",
            M / "test_joint_mount_guide.py",
            M / "workcell/direct_access/pickup_rack.py",
            M / "joint_mount_retention_hms.py",
            M / "workcell/fieldbus/chd_command_age.c",
        ]
    )
    paths.extend(p for p in (M / "workcell/fieldbus/chd_watchdog").iterdir() if p.is_file())
    guide = B / "positioning/station-guide"
    paths.extend(
        p
        for p in guide.rglob("*")
        if p.is_file() and guide / "scanner/transmission" not in p.parents
    )
    paths.extend(sorted(M.glob("joint_mount_guide_*.py")))
    paths.extend([M / "pickup_guide_geometry.py", M / "test_joint_mount_guide.py"])
    dataset = M / "workcell/dataset/recorded-bead"
    paths.extend(dataset / n for n in ("README.md", "LICENSE", "prospective-published.json", "prospective-integration.json", "prospective-protocol.json", "prospective-qualification.json"))
    paths.extend(dataset / n for n in ("prospective-integration-zeiss.json", "prospective-adaptive.json"))
    enrollment = B / "chd-20/bearing-loads/tilt-bench/optical-window/field-transfer/field-identity/strip-readout/marked-site/transfer-enrollment.json"
    heldout = enrollment.parent / "directional-return/heldout.json"
    donors = list(json.loads(enrollment.read_text())["cases"].values()) + list(json.loads(heldout.read_text())["cases"].values())
    for donor in donors:
        folder = M / "workcell/results/recorded-bead/adaptive-survey" / donor["donor"]
        paths.extend(folder / name for name in donor["files"])
    xy = heldout.parent / "registered-xy/transfer.json"
    for donor in json.loads(xy.read_text())["cases"].values():
        folder = M / "workcell/results/recorded-bead" / donor["session"]
        paths.extend(folder / name for name in donor["files"])
    paths.extend(dataset / name for name in ("source.json", "volume.npz"))
    rates = B / "chd-20/metrology/nmotion-host/sampled-reference/rate-transfer/enrollment.json"
    for case in json.loads(rates.read_text())["cases"].values():
        source = M / "workcell/results/recorded-bead" / case["session"]
        paths.extend(source / name for name in case["files"])
    for field in ("reverse-focus", "liu-row-8", "liu-row-17", "zeiss-lls7", "liu-row-13", "zeiss-fs000", "zeiss-fs100", "zeiss-fs050", "zeiss-fw040", "zeiss-ac155", "zeiss-fw075", "zeiss-fs075", "zeiss-ac180"):
        paths.extend((dataset / field).glob("*"))
    paths.extend(
        M / "workcell" / name
        for name in (
            "fine_section_release.py",
            "fine_section_gate.py",
            "test_fine_section.py",
            "results/fine-sections/sealed.json",
        )
    )
    for run in ("live-balanced", "live-focus-side-load"):
        paths.extend(p for p in (B / "positioning" / run).rglob("*") if p.is_file())
    paths.extend(sorted((F / "sampled-controller").glob("*conformance.json")))
    paths.extend(
        [
            F / "sampled-controller/gauge-readback.json",
            B / "positioning/README.md",
            B / "positioning/acceptance.json",
            M / "joint_mount_positioning.py",
            M / "actuator-spec.md",
            M / "nmotion-chd.md",
            M / "joint_mount_chd_screen.py",
            M / "joint_mount_socket_limits.py",
            M / "joint_mount_socket_fit.py",
            M / "joint_mount_socket_trial.py",
            M / "joint_mount_socket_replay.py",
            B / "positioning/fixture-regression.txt",
            B / "positioning/socket-alignment.md",
            B / "positioning/socket-limits.json",
            B / "positioning/socket-step-fit.json",
            B / "positioning/socket-placements.json",
            B / "positioning/nmotion-screen.json",
            B / "positioning/live-replay.json",
        ]
    )
    paths.extend(
        p
        for p in (C / "wrist-proof").iterdir()
        if p.is_file()
        and p.suffix in (".md", ".blend", ".step", ".csv", ".stl", ".pdf", ".png")
    )
    paths.extend(
        [
            C / "receiver-clearance.json",
            C / "wrist-proof/reference-budget.json",
            F / "sampled-controller/README.md",
            F / "sampled-controller/audit.json",
            F / "sampled-controller/controller-results.pdf",
            F / "sampled-controller/native-regression.txt",
            F / "sampled-controller/legacy-mcp-tests.txt",
            F / "sampled-controller/microscope-holdout/inspection.jpg",
            F / "sampled-controller/microscope-holdout/acceptance.json",
            C / "wrist-proof/blender-readback.json",
            C / "wrist-proof/properties.json",
        ]
    )
    paths.extend(
        M / "generated" / n
        for n in (
            "interface-inspection.pdf",
            "link.step",
            "elbow.step",
            "microscope-cup-tool.step",
        )
    )
    paths.extend(
        B / "dynamic-loads/power" / n for n in ("reserve-panel.pdf", "README.md")
    )
    paths.extend(
        p
        for p in (B / "dynamic-loads/power/layout").rglob("*")
        if p.is_file() and p.suffix in (".step", ".blend", ".pdf")
    )
    for row in rows(V / "pcb-index.csv")[1:]:
        board = ROOT / row[2]
        family = board.parent
        paths.extend(
            [
                board,
                *family.glob("*.kicad_sch"),
                *family.glob("*.kicad_pro"),
                *family.glob("*.kicad_sym"),
                *family.glob("*.pretty/*.kicad_mod"),
                *family.glob("*-lib-table"),
                *family.glob("*bom*.csv"),
            ]
        )
    paths.extend(
        [V / "configured-bom.png", V / "reader-routing.pdf", V / "reader-schematic.pdf"]
    )
    paths.extend(x for x in E.rglob("*") if x.is_file())
    paths.extend(
        V / x
        for x in [
            "README.md",
            "current-design.pdf",
            "chd-microscope-design.pdf",
            "current-bom.xlsx",
            "print-fit-parts.zip",
            "pcb-atlas.pdf",
            "pcb-index.csv",
            "current-design.jpg",
            "printable-parts.jpg",
        ]
    )
    paths.extend(V.glob("*.png"))
    paths.extend(
        [
            M / "README.md",
            M / "workcell/PLAN.md",
            F / "README.md",
            F / "system-audit.json",
            F / "microscope/acceptance.json",
        ]
    )
    mech = M / "workcell/mechanical"
    paths.extend([mech / "README.md", *sorted(mech.glob("*.stl"))])
    paths.extend(
        [
            x
            for x in (M.parent / "pcb").rglob("*")
            if x.is_file()
            and (
                x.suffix in (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".pdf")
                or "fab" in x.parts
            )
        ]
    )
    archive = V / "design-files.zip"
    with TemporaryDirectory(dir=V) as temp:
        candidate = Path(temp) / archive.name
        with ZipFile(candidate, "w", ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(set(paths)):
                z.write(p, p.relative_to(ROOT))
            z.writestr(
                "START-HERE.txt",
                "Open hardware/actuator/modular/generated/post-mount/review/README.md for the design index. The CHD-20 four-axis installation with post clamps is in chd-20/metrology/dc-bus/terminals/mechanics/post-clamp under post-mount. The design workbook, PCB atlas, printable fit files, and status are in the same directory. To reproduce the four-axis microscope acceptance run, open hardware/actuator/modular/workcell/microscope_acceptance/README.md. Other engineering workflows can use this bundle as an overlay on the HMS repository.\n",
            )
        with ZipFile(candidate) as z:
            assert z.testzip() is None
        candidate.replace(archive)


if __name__ == "__main__":
    contact_sheets()
    workbook()
    design_pdf()
    include_fixture_prints()
    bundle()
