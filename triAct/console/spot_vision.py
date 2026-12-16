"""Distinguish compact dark marks on a moving optical witness from image-fixed marks."""

import base64
import hashlib
from io import BytesIO
import math

import cv2
import numpy as np
from PIL import Image

from .stage_registration import image_shift


class FieldQuality(ValueError):
    """Readable camera pixels that cannot support this inspection."""

    def __init__(self, reason, exposure_multiplier=None):
        super().__init__(reason)
        self.exposure_multiplier = exposure_multiplier


class UnresolvedProbe(ValueError):
    """Both displaced exposures agree and the field returned, but visible travel was too small."""


def unpack_region(receipt, encoded):
    """Recover each ADC word and verify both the MCP PNG and its native rectangle."""
    raw = base64.b64decode(encoded, validate=True)
    if hashlib.sha256(raw).hexdigest() != receipt["png_sha256"]:
        raise ValueError("The specimen tile PNG digest changed.")
    with Image.open(BytesIO(raw)) as image:
        if image.format != "PNG" or list(image.size) != receipt["box_xywh"][2:]:
            raise ValueError("Unexpected native tile dimensions or format.")
        words = np.array(image)
    shift = receipt["png_left_shift"]
    if words.ndim != 2 or np.any(words & ((1 << shift) - 1)):
        raise ValueError("The PNG does not encode an exact native tile.")
    dtype = "u1" if receipt["valid_bits"] == 8 else "<u2"
    counts = (words >> shift).astype(dtype)
    if hashlib.sha256(counts.tobytes()).hexdigest() != receipt["counts_sha256_le"]:
        raise ValueError("The decoded native counts differ from the ROI receipt.")
    return counts


def features(counts, region, drop):
    """Threshold a locally background-corrected intensity image in native full-scale units."""
    if not math.isfinite(drop) or not 0 < drop < 1:
        raise ValueError("Set a fractional minimum dark contrast between zero and one.")
    if min(counts.shape) < 192:
        raise FieldQuality(
            "The inspection area must contain at least 192 photosites per side."
        )
    bits = region["valid_bits"]
    signal = counts.astype(np.float32) / ((1 << bits) - 1)
    bright = np.mean(signal >= 0.995) > 0.015
    dark = np.mean(signal <= 0.005) > 0.015
    if bright or dark:
        multiplier = 0.5 if bright and not dark else 2 if dark and not bright else None
        raise FieldQuality("The inspection field is clipped.", multiplier)
    if np.median(signal) < 0.04:
        raise FieldQuality("The inspection field is too dark at this exposure.", 2)
    # Average equal-area cells for both monochrome and Bayer cameras. This
    # cancels the regular CFA gain pattern while keeping physical coordinates.
    h, w = counts.shape
    cells = (
        signal[: h // 2 * 2, : w // 2 * 2]
        .reshape(h // 2, 2, w // 2, 2)
        .mean(axis=(1, 3))
    )
    background = cv2.GaussianBlur(cells, (0, 0), 6)
    deficit = background - cells
    _, labels, boxes, centers = cv2.connectedComponentsWithStats(
        (deficit > drop).astype(np.uint8)
    )
    spots, excluded = [], []
    for label, ((x, y, width, height, area), center) in enumerate(
        zip(boxes[1:], centers[1:]), 1
    ):
        if area < 4:
            continue
        excluded.append([int(x), int(y), int(width), int(height)])
        if (
            area > 220
            or max(width, height) > 18
            or min(x, y) < 3
            or x + width > cells.shape[1] - 3
            or y + height > cells.shape[0] - 3
        ):
            continue
        native_xy = (2 * center + 0.5 + region["box_xywh"][:2]).tolist()
        spots.append(
            dict(
                xy=native_xy,
                area_cells=int(area),
                peak_drop=float(deficit[labels == label].max()),
            )
        )
    if len(spots) > 64:
        raise FieldQuality("This field is too dense for an isolated-spot inspection.")
    return dict(cells=cells, spots=spots, excluded=excluded, box=region["box_xywh"])


def texture_shift(first, other):
    """Measure glass displacement in disjoint patches containing none of the candidate marks."""
    h, w = first["cells"].shape
    ys, xs = np.linspace(0, h, 4, dtype=int), np.linspace(0, w, 4, dtype=int)
    patches = []
    for ya, yb in zip(ys, ys[1:]):
        for xa, xb in zip(xs, xs[1:]):
            if any(
                x < xb + 3 and x + sw > xa - 3 and y < yb + 3 and y + sh > ya - 3
                for x, y, sw, sh in first["excluded"] + other["excluded"]
            ):
                continue
            a, b = (f["cells"][ya:yb, xa:xb] for f in (first, other))
            if min(a.std(), b.std()) < 0.008:
                continue
            try:
                proof = image_shift(a, b, 2)
            except ValueError:
                continue
            patches.append(
                dict(cell_box=[int(v) for v in (xa, ya, xb - xa, yb - ya)], **proof)
            )
    if len(patches) < 2:
        raise ValueError(
            "Two independent areas of unambiguous background texture were unavailable."
        )
    shifts = np.array([p["shift_xy_px"] for p in patches])
    center = np.median(shifts, axis=0)
    if np.max(np.linalg.norm(shifts - center, axis=1)) > 1.2:
        raise ValueError(
            "The independent texture areas disagree about the slide displacement."
        )
    return dict(shift_xy_px=center.tolist(), patches=patches)


def matches(spot, available, delta=(0, 0), radius=2.2):
    target = np.array(spot["xy"]) + delta
    return [
        i
        for i, other in enumerate(available)
        if 0.55 <= other["area_cells"] / spot["area_cells"] <= 1.8
        and np.linalg.norm(np.array(other["xy"]) - target) <= radius
    ]


def unique_match(spot, available, peers, delta):
    found = matches(spot, available, delta)
    if len(found) != 1:
        return None
    i = found[0]
    # One detected spot cannot independently witness two original marks.
    if sum(i in matches(p, available, delta) for p in peers) != 1:
        return None
    return i


def mark_hypotheses(spot, peers, f, v):
    options = {}
    # Both hypotheses must keep the entire mark inside this tile.
    # Disappearance over its edge cannot establish image fixation.
    x, y, width, height = f["box"]
    margin = 4 + 2 * math.sqrt(spot["area_cells"])
    possible_centers = np.array([spot["xy"], np.array(spot["xy"]) + v])
    if np.any(possible_centers < [x + margin, y + margin]) or np.any(
        possible_centers > [x + width - margin, y + height - margin]
    ):
        return options
    for label, delta in (("moves_with_glass", v), ("image_fixed", (0, 0))):
        i = unique_match(spot, f["spots"], peers, delta)
        # Alternative feasible matches (including a different peer's
        # other hypothesis) make identity ambiguous at this position.
        if i is None:
            continue
        other_delta = (0, 0) if label == "moves_with_glass" else v
        if any(i in matches(p, f["spots"], other_delta) for p in peers):
            continue
        options[label] = i
    return options


def classify(origin, repeated, shifted, moved_repeat, returned):
    comparisons = [
        texture_shift(origin, f) for f in (repeated, shifted, moved_repeat, returned)
    ]
    vectors = np.array([r["shift_xy_px"] for r in comparisons])
    if max(np.linalg.norm(vectors[[0, 3]], axis=1)) > 1.2:
        raise ValueError(
            "The duplicated origin or returned field differs from its initial position."
        )
    if np.linalg.norm(vectors[1] - vectors[2]) > 1.2:
        raise ValueError(
            "Independent texture did not confirm a stable, resolvable stage challenge."
        )
    if np.linalg.norm(vectors[1]) < 6:
        raise UnresolvedProbe("The field returned to its origin, but the challenged axis produced less than six native pixels of visible travel.")
    peers = origin["spots"]
    records = []
    for spot in peers:
        category = "inconclusive"
        stable = all(
            unique_match(spot, f["spots"], peers, (0, 0)) is not None
            for f in (repeated, returned)
        )
        evidence = []
        if stable:
            for f, v in zip((shifted, moved_repeat), vectors[1:3]):
                choices = mark_hypotheses(spot, peers, f, v)
                evidence.append({label: f["spots"][i]["xy"] for label, i in choices.items()})
            if (
                len(evidence[0]) == len(evidence[1]) == 1
                and evidence[0].keys() == evidence[1].keys()
            ):
                category = next(iter(evidence[0]))
        records.append(
            dict(**spot, classification=category, shifted_observations=evidence)
        )
    return dict(marks=records, texture=comparisons)
