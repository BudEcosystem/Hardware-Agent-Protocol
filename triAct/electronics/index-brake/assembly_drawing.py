"""Draw each board face and its actual fitted land centres from saved KiCad coordinates."""

from pathlib import Path
import pcbnew as pcb

BASE = Path(__file__).resolve().parent
board = pcb.LoadBoard(str(BASE / "index-brake.kicad_pcb"))
svg = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="600" viewBox="0 0 1000 600">',
    '<rect width="1000" height="600" fill="#f7f6ef"/><g font-family="sans-serif" fill="#193b3a">',
]


def label(x, y, text, size=14):
    svg.append(f'<text x="{x}" y="{y}" font-size="{size}">{text}</text>')


label(45, 52, "Index brake optical reader · assembly", 30)
label(
    45,
    84,
    "18.0 × 28.6 × 1.0 mm  /  Viewed directly at each face  /  Gold = lands, blue = pad 1",
    17,
)
for side, left, title in [
    (False, 78, "TOP  ·  components and cable"),
    (True, 475, "BOTTOM  ·  optical heads"),
]:
    label(left - 19, 129, title, 17)
    scale, top = 13, 154

    def point(p):
        localx, localy = p.x / 1e6 - 100, p.y / 1e6 - 100
        return left + scale * (18 - localx if side else localx), top + scale * localy

    svg.append(
        f'<rect x="{left}" y="{top}" width="{18*scale}" height="{28.6*scale}" rx="3" fill="#d5e5d8" stroke="#1e5143" stroke-width="2"/>'
    )
    for f in board.GetFootprints():
        ref = f.GetReference()
        x, y = point(f.GetPosition())
        if ref.startswith("H"):
            svg.append(
                f'<circle cx="{x}" cy="{y}" r="{1.15*scale}" fill="#f7f6ef" stroke="#3d6761"/>'
            )
            continue
        if side != f.IsFlipped() and ref != "J1":
            continue
        for pad in f.Pads():
            px, py = point(pad.GetPosition())
            box = pad.GetBoundingBox()
            w, h = box.GetWidth() / 1e6 * scale, box.GetHeight() / 1e6 * scale
            fill = "#367ca2" if pad.GetNumber() == "1" else "#b7873f"
            svg.append(
                f'<rect x="{px-w/2:.2f}" y="{py-h/2:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}" rx="1"/>'
            )
            if pad.GetDrillSize().x:
                svg.append(
                    f'<circle cx="{px}" cy="{py}" r="{pad.GetDrillSize().x/2e6*scale:.2f}" fill="#f7f6ef"/>'
                )
        if ref in ("Q1", "Q2"):
            svg.append(
                f'<rect x="{x-2*scale}" y="{y-2.55*scale}" width="{4*scale}" height="{5.1*scale}" fill="none" stroke="#365f54" stroke-width="1.5"/>'
            )
            label(x + 32, y + 4, ref + "  " + ("LOCK" if ref == "Q1" else "FREE"))
        elif ref == "J1":
            label(x + (20 if not side else -54), y - 29, ref, 13)
        else:
            label(
                x + 15 if ref not in ("R1", "R2", "R3", "R4") else x - 30,
                y + 6,
                ref,
                12,
            )
label(
    45,
    568,
    "J1  ·  1 V3  ·  2 HRET  ·  3 Z_LOCK  ·  4 Z_FREE.  Housing and pads shown at their native coordinates.",
    16,
)
svg.append("</g></svg>")
(BASE / "review/assembly.svg").write_text("\n".join(svg) + "\n")
