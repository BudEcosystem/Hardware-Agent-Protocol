"""Make exact-size neutral ink artwork and cell matrix for three tags on each moving station."""

from pathlib import Path
import json
import cv2
from geometry import SOURCES

P = Path(__file__).resolve().parent
d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
out = {}
svg = []
for i, tag in enumerate(tag for s in SOURCES.values() for tag in s["ids"]):
    mat = cv2.aruco.generateImageMarker(d, tag, 6)
    out[str(tag)] = (mat // 255).tolist()
    x = (i % 4) * 13 + 5
    y = (i // 4) * 14 + 5
    svg.append(
        f'<g transform="translate({x} {y})"><rect x="-0.8" y="-0.8" width="5.6" height="5.6" fill="white"/>'
    )
    for j, row in enumerate(mat):
        for k, cell in enumerate(row):
            if cell == 0:
                svg.append(
                    f'<rect x="{k * 2 / 3:.6f}" y="{j * 2 / 3:.6f}" width=".666667" height=".666667"/>'
                )
    svg.append(
        f'<text x="-0.2" y="8" font-family="sans-serif" font-size="2">ID {tag}</text></g>'
    )
(P / "cad/markers.json").write_text(json.dumps(out) + "\n")
(P / "cad/Marker masters.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg" width="56mm" height="32mm" viewBox="0 0 56 32"><rect width="56" height="32" fill="white"/>'
    + "".join(svg)
    + '<path d="M5 29h10" stroke="black" stroke-width=".15"/><text x="17" y="30" font-family="sans-serif" font-size="2">10 mm scale</text></svg>\n'
)
