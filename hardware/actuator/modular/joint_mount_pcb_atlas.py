"""Plot both copper faces of the current repository boards using KiCad and CairoSVG."""

import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
from concurrent.futures import ThreadPoolExecutor

import cairosvg
from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.pdfgen import canvas

M = Path(__file__).resolve().parent
ROOT = M.parents[2]
OUT = M / "generated/post-mount/review"
READER = M / "workcell/electronics/reader-panel.kicad_pcb"


def plot(job):
    board, side, output = job
    svg = output.with_suffix(".svg")
    subprocess.run(
        [
            os.environ.get("KICAD_CLI", "kicad-cli"),
            "pcb",
            "export",
            "svg",
            "--layers",
            f"{side}.Cu,{side}.Silkscreen,Edge.Cuts",
            "--page-size-mode",
            "2",
            "--exclude-drawing-sheet",
            "--mode-single",
            *(["--mirror"] if side == "B" else []),
            "-o",
            str(svg),
            str(board),
        ],
        check=True,
        capture_output=True,
    )
    cairosvg.svg2pdf(url=str(svg), write_to=str(output))


def group(board):
    if board == READER:
        return "Four-knob workcell reader"
    if board.is_relative_to(M):
        return "Modular development and test hardware"
    if board.is_relative_to(ROOT / "hardware"):
        return "Actuator electronics"
    if board.name == "EE-SX1320.kicad_pcb":
        return "Objective fork sensor reference"
    return "TriAct instrument electronics"


def build():
    boards = [
        READER,
        *sorted(
            set(
                p
                for base in [ROOT / "hardware/actuator", ROOT / "triAct"]
                for p in base.rglob("*.kicad_pcb")
            )
            - {READER}
        ),
    ]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        jobs = [
            (p, side, folder / f"{i}-{side}.pdf")
            for i, p in enumerate(boards)
            for side in "FB"
        ]
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(plot, jobs))
        writer = PdfWriter()
        with (OUT / "pcb-index.csv").open("w") as index:
            ix = csv.writer(index)
            ix.writerow(
                ["Page", "Design", "Board file", "Related schematic", "Local BOM"]
            )
            for i, board in enumerate(boards):
                p = folder / "title.pdf"
                c = canvas.Canvas(str(p), pagesize=(900, 570))
                c.setFillColorRGB(0.06, 0.18, 0.20)
                c.setFont("Helvetica", 11)
                c.drawString(30, 540, group(board))
                c.drawRightString(870, 540, f"{i+1} / {len(boards)}")
                c.setFont("Helvetica-Bold", 26)
                c.drawString(30, 496, board.stem)
                for x, label in [
                    (30, "Front copper and legend"),
                    (463, "Back copper and legend, underside view"),
                ]:
                    c.setFont("Helvetica", 12)
                    c.drawString(x, 454, label)
                c.setFont("Helvetica", 8)
                c.drawString(30, 24, str(board.relative_to(ROOT)))
                c.showPage()
                c.save()
                page = writer.add_page(PdfReader(p).pages[0])
                for j, side in enumerate("FB"):
                    overlay = PdfReader(folder / f"{i}-{side}.pdf").pages[0]
                    w, h = map(float, (overlay.mediabox.width, overlay.mediabox.height))
                    k = min(398 / w, 345 / h)
                    tr = (
                        Transformation()
                        .scale(k)
                        .translate(
                            30 + 433 * j + (398 - k * w) / 2, 76 + (345 - k * h) / 2
                        )
                    )
                    page.merge_transformed_page(overlay, tr)
                writer.add_outline_item(board.stem, i)
                sch = board.with_suffix(".kicad_sch")
                ix.writerow(
                    [
                        i + 1,
                        group(board),
                        board.relative_to(ROOT),
                        sch.relative_to(ROOT) if sch.exists() else "",
                        " | ".join(
                            str(x.relative_to(ROOT))
                            for x in sorted(board.parent.glob("*bom*.csv"))
                        ),
                    ]
                )
        writer.write(OUT / "pcb-atlas.pdf")


if __name__ == "__main__":
    build()
