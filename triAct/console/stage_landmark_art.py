"""Generate a 1:1 transmitted-light chromium artwork using the measured camera field."""

import argparse
import json
import math
from pathlib import Path
import random
from xml.sax.saxutils import escape

import cv2


def design(fov_um, native_px, marker_id, bayer, min_feature_um):
    """Return chrome rectangles and discs in slide-centred micrometres, viewed from the objective."""
    if (
        len(fov_um) != 2
        or len(native_px) != 2
        or any(not math.isfinite(v) or v <= 0 for v in (*fov_um, min_feature_um))
        or any(type(n) is not int or n < 64 for n in native_px)
        or type(marker_id) is not int
        or not 0 <= marker_id < 50
    ):
        raise ValueError(
            "Supply finite measured X/Y fields, native resolution and a valid mask feature limit/ID."
        )
    ux, uy = [f / n for f, n in zip(fov_um, native_px)]
    roi = min(min(512, n - n % 4) * u for n, u in zip(native_px, (ux, uy)))
    pitch = roi * (0.28125 / 6)
    side = pitch * 6
    lattice = roi / 256
    min_diameter = 5.5 * lattice
    if (
        pitch / max(ux, uy) / (2 if bayer else 1) < 4
        or min_diameter < min_feature_um
        or 1.3 * roi > 24000
    ):
        raise ValueError(
            "This camera mode, slide format or specified process cannot resolve the artwork."
        )
    code = cv2.aruco.generateImageMarker(
        cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), marker_id, 6
    )
    rects = [
        (float((c - 3) * pitch), float((r - 3) * pitch), pitch, pitch)
        for r in range(6)
        for c in range(6)
        if code[r, c] == 0
    ]
    # Same non-periodic chrome pattern at all scales. A one-cell clear moat
    # around the mark leaves separate image data for code-excluded matching.
    rng = random.Random(730196)
    dots = []
    for _ in range(3500):
        x, y = (rng.uniform(-0.64, 0.64) * roi for _ in range(2))
        radius = rng.uniform(2.75, 5.5) * lattice
        if max(abs(x), abs(y)) - radius < side / 2 + pitch + 2 * lattice:
            continue
        if all(
            math.hypot(x - a, y - b) >= radius + r + min_diameter for a, b, r in dots
        ):
            dots.append((x, y, radius))
    return dict(
        fov_um=list(fov_um),
        native_px=list(native_px),
        um_per_photosite=[ux, uy],
        central_roi_short_side_um=roi,
        black_square_side_um=side,
        cell_um=pitch,
        clear_moat_um=pitch,
        minimum_line_or_space_um=min(min_diameter, pitch),
        marker_id=marker_id,
        bayer=bayer,
        rects=rects,
        dots=dots,
    )


def svg(geometry, objective, fov_source):
    if objective not in (4, 10, 20, 40) or not fov_source.strip():
        raise ValueError(
            "Identify the dry objective and the source of the field dimensions."
        )
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="75mm" height="25mm" viewBox="0 0 75000 25000">',
        "<title>Single stage landmark. Black is opaque chrome on transparent glass.</title>",
        f'<desc>Dry {objective}x. FOV in micrometres {geometry["fov_um"]}; native pixels {geometry["native_px"]}; FOV source {escape(fov_source)}.</desc>',
        '<g transform="translate(37500 12500)" fill="black">',
    ]
    for x, y, w, h in geometry["rects"]:
        lines.append(
            f'<rect x="{x:.6f}" y="{y:.6f}" width="{w:.6f}" height="{h:.6f}"/>'
        )
    for x, y, r in geometry["dots"]:
        lines.append(f'<circle cx="{x:.6f}" cy="{y:.6f}" r="{r:.6f}"/>')
    return "\n".join([*lines, "</g></svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fov-um", type=float, nargs=2, required=True, metavar=("WIDTH", "HEIGHT")
    )
    parser.add_argument(
        "--native-px", type=int, nargs=2, required=True, metavar=("WIDTH", "HEIGHT")
    )
    parser.add_argument("--marker-id", type=int, required=True)
    parser.add_argument("--sampling", choices=["bayer", "mono"], required=True)
    parser.add_argument("--min-feature-um", type=float, required=True)
    parser.add_argument("--objective", type=int, required=True, choices=[4, 10, 20, 40])
    parser.add_argument(
        "--fov-source", required=True, help="Optical calibration or fixture record ID"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    g = design(
        args.fov_um,
        args.native_px,
        args.marker_id,
        args.sampling == "bayer",
        args.min_feature_um,
    )
    args.output.write_text(svg(g, args.objective, args.fov_source))
    print(
        json.dumps({k: v for k, v in g.items() if k not in ("rects", "dots")}, indent=2)
    )
