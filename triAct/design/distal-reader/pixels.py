"""Cross-check the free-running Blender camera images with the shared production detector."""

import hashlib
import json
import math
import sys
from pathlib import Path
import cv2
import numpy as np

P = Path(__file__).resolve().parent
sys.path[:0] = [str(P), str(P.parents[2]), str(P.parent)]
from geometry import SOURCES  # noqa: E402
import iris_geometry  # noqa: E402
import beam_geometry  # noqa: E402
from triAct.distal_reader.vision import Target  # noqa: E402


def verify():
    out = {}
    fx = 3264 / (2 * math.tan(math.radians(65 / 2)))
    for st, row in SOURCES.items():
        ob = st == "iris"
        control = "iris_pct" if ob else "beam_path"
        off = np.array([[-2, -2], [2, -2], [2, 2], [-2, 2]], float)
        ref = {}
        moving = row["ids"][2]
        for n, c in zip(row["ids"], row["centres"]):
            if n != moving:
                ref[str(n)] = (off + [c[0], c[1] if ob else -c[2]]).tolist()
        v = np.array([23.0, -14.0])
        r = np.linalg.norm(v)
        cfg = dict(
            intrinsics=[[fx, 0, 1631.5], [0, fx, 1223.5], [0, 0, 1]],
            distortion=[0.0] * 5,
            fixed_tags_mm=ref,
            moving_tag=moving,
            origin_mm=[0, -32] if ob else [35, -264],
            zero_direction=(v / r).tolist() if ob else [1, 0],
            marker_side_mm=4.0,
            minimum_side_px=100.0,
            reference_limit_mm=0.07,
            side_limit_mm=0.06,
            path_limit_mm=0.06,
            qualified_error=0.11 if ob else 0.025,
            burst_limit=0.05,
            position_domain=[-14, 14] if ob else [-0.1, 6.2],
            shape=[2448, 3264],
            roi_xywh=[0, 0, 3264, 2448],
            radius_mm=r,
        )
        tar = Target(control, cfg)
        rows = []
        for i, angle in enumerate((-40.0, 0.0, 40.0)):
            fp = P / "review" / f"{st}-camera-{i}.jpg"
            data = fp.read_bytes()
            result = tar.measure_pixels(
                cv2.imdecode(np.frombuffer(data, "u1"), cv2.IMREAD_GRAYSCALE)
            )
            truth = (
                iris_geometry.lever_angle_deg(angle)
                if ob
                else beam_geometry.selector_travel_mm(angle * 18 / 40)
            )
            error = result["position"] - truth
            rows.append(
                dict(
                    file=fp.name,
                    sha256=hashlib.sha256(data).hexdigest(),
                    expected_native_geometry=truth,
                    error=error,
                    **result,
                )
            )
            assert abs(error) < cfg["qualified_error"], (st, i, truth, result, error)
        out[control] = dict(cad_only_synthetic_pinhole=cfg, frames=rows)
    receipt = dict(
        native_sha256=hashlib.sha256(
            (P / "review/Distal-reader-workstation.blend").read_bytes()
        ).hexdigest(),
        stations=out,
    )
    (P / "review/pixel-check.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return out


if __name__ == "__main__":
    for k, v in verify().items():
        print(k, [(round(x["position"], 4), round(x["error"], 4)) for x in v["frames"]])
