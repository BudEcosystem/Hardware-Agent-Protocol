import json, sys
from pathlib import Path
import cv2

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[2]))
from triAct.stage_datum.vision import DICT
from triAct.stage_datum.layout import FIXED, MOVING

grids = {
    k: (cv2.aruco.generateImageMarker(DICT, int(k), 7) // 255).tolist()
    for k in (*FIXED, *MOVING)
}
(P / "cad/grids.json").write_text(json.dumps(grids) + "\n")
svg = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="31mm" viewBox="0 0 100 31"><rect width="100" height="31" fill="white"/>'
]
for j, (k, g) in enumerate(grids.items()):
    x = 3 + j * 15
    for r, row in enumerate(g):
        for c, val in enumerate(row):
            if val == 0:
                svg.append(
                    f'<rect x="{x + 6 * c / 7:.6f}" y="{3 + 6 * r / 7:.6f}" width="{6 / 7:.7f}" height="{6 / 7:.7f}"/>'
                )
    svg.append(f'<text x="{x}" y="14.5" font-size="3">{k}</text>')
svg.append(
    '<path d="M3 21v2m0-1h20m0-1v2" stroke="black" stroke-width=".2"/><text x="26" y="23" font-size="3">20 mm • print 100% • survey each 6.00 mm black edge</text></svg>'
)
(P / "cad/Stage datum marks.svg").write_text("".join(svg))
