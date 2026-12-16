"""Decode actual native material renders with the separately known ideal Blender camera."""

from pathlib import Path
from tempfile import gettempdir
import json, sys
import numpy as np
from PIL import Image, ImageDraw

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[2]))
from triAct.stage_datum.fixture import profile, camera_pose, project
from triAct.stage_datum.vision import decode, corners
from triAct.stage_datum.reader import sha

p = profile()
p["distortion"] = [0.0] * 5
p["fixed_pixel_centers"] = {
    k: project(corners(v, p["side_mm"]), p, camera_pose()).mean(0).tolist()
    for k, v in p["fixed_mm"].items()
}
rows = []
sheet = Image.new("RGB", (1000, 820), "white")
draw = ImageDraw.Draw(sheet)
for index, (x, y) in enumerate([(-9, -7), (-9, 7), (9, -7), (9, 7), (0, 0)]):
    path = Path(gettempdir()) / "triact-stage-datum-views" / f"{x}_{y}.png"
    b = path.read_bytes()
    m = decode(b, p)
    rows.append(
        dict(
            expected=[x, y],
            decoded=[m["x_mm"], m["y_mm"]],
            radial_error_mm=float(
                np.linalg.norm(np.array([x, y]) - [m["x_mm"], m["y_mm"]])
            ),
            png_sha256=sha(b),
            detected=list(m["corners_px"]),
            source="Blender CAD material render",
        )
    )
    if index < 4:
        im = Image.open(path)
        im.thumbnail((490, 368))
        ox = (index % 2) * 500
        oy = (index // 2) * 410
        sheet.paste(im, (ox, oy))
        draw.text(
            (ox + 12, oy + 376),
            f"CAD {x:+d}, {y:+d} mm   |   read {m['x_mm']:+.3f}, {m['y_mm']:+.3f} mm",
            fill="black",
        )
sheet.save(P / "review/Stage-range.jpg", quality=91)
(P / "review/installed-pixels.json").write_text(
    json.dumps(
        dict(
            native_sha256=sha(
                (P / "review/Stage-datum-workstation.blend").read_bytes()
            ),
            rows=rows,
        ),
        indent=2,
    )
    + "\n"
)
