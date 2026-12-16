"""Blinded local-model and native-pixel checks on two microscope acquisitions."""

import asyncio
import json
import math
from hashlib import sha256
from io import BytesIO

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

from joint_mount_chd_force_direction import DIRECTORY, DEST
from joint_mount_chd_native_spot import refine
from joint_mount_chd_visual import local_locate, render
from joint_mount_chd_visual_challenge import encode


async def run():
    folder = DIRECTORY / "vision-challenge"
    folder.mkdir(exist_ok=True)
    cases = []
    sim = DEST.parents[1] / "simulation/13000/visual-transfer"
    for specimen in ("liu-row-8-local", "zeiss-lls7-local"):
        source = sim / specimen
        episode = json.loads((source / "result.json").read_text())
        fid = next(r["frame_id"] for r in episode["trace"] if "visual_measurement" in r)
        frame = next(
            f
            for r in episode["calls"]
            if r["name"] == "stream_frames"
            for f in r["result"]
            if f["frame_id"] == fid
        )
        raw = (source / "frames" / (fid + ".png")).read_bytes()
        assert sha256(raw).hexdigest() == frame["sha256"]
        a = np.asarray(Image.open(BytesIO(raw)))
        x, y = frame["bead_center_px"]
        variants = [
            ("observed", a, (x, y)),
            ("horizontal", np.fliplr(a), (47 - x, y)),
            ("vertical", np.flipud(a), (x, 47 - y)),
            ("quarter-turn", np.rot90(a), (y, 47 - x)),
        ]
        if specimen.startswith("zeiss"):
            background = np.full_like(a, int(np.median(a)))
            hot = background.copy()
            hot[20, 28] = 4095
            twin = background.copy()
            ix, iy = np.unravel_index(
                gaussian_filter(a.astype(float), 1).argmax(), a.shape
            )[::-1]
            patch = a[iy - 4 : iy + 5, ix - 4 : ix + 5]
            twin[8:17, 8:17] = patch
            twin[30:39, 30:39] = patch
            variants.extend(
                [
                    ("blank", background, None),
                    ("single-hot-pixel", hot, None),
                    ("equal-doublet", twin, None),
                ]
            )
        for name, arr, xy in variants:
            raw = encode(arr)
            preview = render(raw)
            reading = await local_locate(preview, "qwen2.5vl:3b", coarse=True)
            answer, stats = refine(raw, reading["visual_measurement"])
            error = (
                math.dist([answer["x"], answer["y"]], xy)
                if xy is not None and answer["status"] == "located"
                else None
            )
            passed = (
                answer["status"] == "hold"
                if xy is None
                else error is not None and error <= 1.5
            )
            stem = specimen + "-" + name
            (folder / (stem + ".png")).write_bytes(raw)
            cases.append(
                dict(
                    case=stem,
                    source_frame_id=fid,
                    source_digest=frame["sha256"],
                    image_digest=sha256(raw).hexdigest(),
                    reference_xy=xy,
                    reference_error_px=error,
                    result=answer,
                    fit=stats,
                    inference=reading,
                    passed=passed,
                )
            )
    (folder / "results.json").write_text(
        json.dumps(dict(cases=cases, passed=sum(r["passed"] for r in cases)), indent=2)
        + "\n"
    )


if __name__ == "__main__":
    asyncio.run(run())
