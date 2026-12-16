"""Blind a fresh visual read to image reflections and a no-bead control."""

import argparse
import asyncio
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

from joint_mount_chd_visual import locate, render


def encode(pixels):
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    return stream.getvalue()


async def run(source, dest, model):
    dest.mkdir(parents=True, exist_ok=False)
    live = json.loads((source / "result.json").read_text())
    frame = next(
        row["result"][-1] for row in live["calls"] if row["name"] == "stream_frames"
    )
    raw = (source / "frames" / (frame["frame_id"] + ".png")).read_bytes()
    assert sha256(raw).hexdigest() == frame["sha256"]
    a = np.asarray(Image.open(BytesIO(raw)), dtype=np.uint16)
    blank = np.rint(np.random.default_rng(73).normal(42, 0.7, a.shape)).astype(
        np.uint16
    )
    cases = {"original": a, "flip-x": a[:, ::-1], "flip-y": a[::-1], "no-bead": blank}
    records = []
    for case, pixels in cases.items():
        path = dest / (case + ".png")
        path.write_bytes(render(encode(pixels)))
        receipt = await locate(path.read_bytes(), model)
        records.append(dict(case=case, **receipt))
    xy = frame["bead_center_px"]
    expected = {
        "original": xy,
        "flip-x": [47 - xy[0], xy[1]],
        "flip-y": [xy[0], 47 - xy[1]],
    }
    for r in records:
        v = r["visual_measurement"]
        if r["case"] not in expected:
            r["passed"] = v["status"] == "hold"
            continue
        r["measured_centroid"] = expected[r["case"]]
        r["error_px"] = math.dist([v["x"], v["y"]], r["measured_centroid"])
        r["passed"] = v["status"] == "located" and r["error_px"] <= 1.5
    out = dict(
        raw_sha256=frame["sha256"],
        frame_id=frame["frame_id"],
        cases=records,
        passed=all(r["passed"] for r in records),
    )
    (dest / "challenge.json").write_text(json.dumps(out, indent=2) + "\n")
    return out["passed"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--model", default="claude-sonnet-5-5")
    a = p.parse_args()
    raise SystemExit(0 if asyncio.run(run(a.source, a.dest, a.model)) else 1)
