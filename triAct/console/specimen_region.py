"""Read an exact rectangle from an accepted, archived specimen-camera exposure."""

import base64
import hashlib
from io import BytesIO
import json
import re

import numpy as np
from PIL import Image

from .camera_focus import native_pixels

MAX_SIDE = 1024


def accepted_source(directory, events, frame_id, source_sha256):
    if not re.fullmatch(r"[a-f0-9]{32}", frame_id) or not re.fullmatch(
        r"[a-f0-9]{64}", source_sha256
    ):
        raise ValueError(
            "Supply the native frame ID and SHA-256 from its acquisition receipt."
        )
    hits = [
        e for e in events if e.get("kind") == "frame" and e.get("frame_id") == frame_id
    ]
    if len(hits) != 1:
        raise ValueError(
            "No unique accepted specimen exposure has that identity in this run."
        )
    e = hits[0]
    raw = f"raw/{frame_id}.npy"
    m = e.get("sensor") or {}
    if (
        e.get("pixel_sha256") != source_sha256
        or m.get("sha256") != source_sha256
        or m.get("frame_id") != frame_id
        or e.get("raw_frame") != raw
        or e.get("frame") != f"frames/{frame_id}.png"
        or not m.get("operation_id")
        or e.get("operation", {}).get("id") != m["operation_id"]
    ):
        raise ValueError("The source identity differs from the accepted camera event.")
    meta = json.loads((directory / "raw" / (frame_id + ".json")).read_bytes())
    if any(k not in meta or meta[k] != v for k, v in m.items()) or any(
        meta.get(k) != e.get(k) for k in ("objective_identity", "stage_reference", "carriage_location")
    ):
        raise ValueError(
            "The stored camera sidecar differs from the accepted exposure."
        )
    return e, native_pixels(directory / raw, m, mmap_mode=None)


def inspect_region(directory, events, frame_id, source_sha256, box):
    x, y, width, height = box
    if (
        any(type(v) is not int for v in box)
        or min(x, y) < 0
        or not 1 <= width <= MAX_SIDE
        or not 1 <= height <= MAX_SIDE
    ):
        raise ValueError("Specify a native rectangle up to 1024 × 1024 photosites.")
    e, source = accepted_source(directory, events, frame_id, source_sha256)
    m = e["sensor"]
    if x + width > m["width"] or y + height > m["height"]:
        raise ValueError("The requested rectangle extends outside the native exposure.")
    crop = source[y : y + height, x : x + width]
    bits = m["valid_bits"]
    span = (1 << bits) - 1
    lo, hi = int(crop.min()), int(crop.max())
    if hi > span:
        raise ValueError("A sample exceeds the stated native bit depth.")
    # PNG viewers use the whole 8- or 16-bit range. A reversible left shift
    # preserves every ADC count while also providing a visible camera image.
    shift = m["storage_bits"] - bits
    png_words = crop.astype(np.uint8 if bits == 8 else np.uint16) << shift
    stream = BytesIO()
    Image.fromarray(png_words).save(stream, format="PNG")
    png = stream.getvalue()
    pattern = m["fourcc"]
    phase = "".join(
        pattern[((y + dy) % 2) * 2 + (x + dx) % 2] for dy in (0, 1) for dx in (0, 1)
    )
    pixels_le = crop.astype("u1" if bits == 8 else "<u2", copy=False).tobytes()
    result = dict(
        frame_id=frame_id,
        source_sha256=source_sha256,
        operation_id=m["operation_id"],
        source_event=e["seq"],
        command_key=e.get("command_key"),
        camera_id=m["camera_id"],
        serial=m["serial"],
        exposure_us=m["exposure_us"],
        gain_pct=m["gain_pct"],
        source_size_xy=[m["width"], m["height"]],
        row_order=m["row_order"],
        box_xywh=list(box),
        source_fourcc=pattern,
        region_fourcc=phase,
        valid_bits=bits,
        png_bits=m["storage_bits"],
        png_left_shift=shift,
        counts_sha256_le=hashlib.sha256(pixels_le).hexdigest(),
        png_sha256=hashlib.sha256(png).hexdigest(),
        min_count=lo,
        max_count=hi,
        mean_count=float(np.mean(crop)),
        black_count=int((crop == 0).sum()),
        saturated_count=int((crop == span).sum()),
    )
    return dict(region=result, png_base64=base64.b64encode(png).decode("ascii"))


def check_points(points):
    if not isinstance(points, list) or not 1 <= len(points) <= 64:
        raise ValueError("Provide one to 64 labeled native points.")
    for point in points:
        if (
            not isinstance(point, dict)
            or set(point) != {"x", "y", "label"}
            or any(
                type(point[k]) not in (float, int)
                or not 0 <= point[k] <= 2**31 - 1
                for k in ("x", "y")
            )
            or not isinstance(point["label"], str)
            or not 1 <= len(point["label"].strip()) <= 64
            or not point["label"].isprintable()
        ):
            raise ValueError(
                "Each point needs finite native coordinates and a printable label of up to 64 characters."
            )


def annotation(directory, source, frame_id, source_sha256, points):
    check_points(points)
    # The caller supplies the completed capture receipt held by the owner of the run.
    e, original = accepted_source(
        directory, [dict(source, kind="frame")], frame_id, source_sha256
    )
    height, width = original.shape
    if any(p["x"] > width - 1 or p["y"] > height - 1 for p in points):
        raise ValueError("A labeled point is outside the original exposure.")
    return dict(
        frame_id=frame_id,
        frame=e["frame"],
        source_sha256=source_sha256,
        source_event=e["seq"],
        source_size_xy=[width, height],
        points=points,
        authorship="agent",
    )
