"""Pixel-only observations of a ruled calibration slide and two etched rings."""

import math
from collections import deque

import numpy as np


def focus_score(pixels):
    arr = pixels.astype(float)
    gx = np.diff(arr, axis=1)
    gy = np.diff(arr, axis=0)
    return float(np.mean(gx**2) + np.mean(gy**2))


def dark_mask(pixels):
    # Between-class variance threshold, in sensor counts.
    hist, edges = np.histogram(pixels, bins=128, range=(0, 4096))
    p = hist / hist.sum()
    w = np.cumsum(p)
    m = np.cumsum(p * np.arange(len(p)))
    weight = w * (1 - w)
    scores = np.divide(
        (m[-1] * w - m) ** 2, weight, out=np.zeros_like(m), where=weight > 1e-9
    )
    return pixels < edges[int(np.argmax(scores)) + 1]


def ring_pair(mask):
    seen = np.zeros_like(mask, dtype=bool)
    rows, cols = mask.shape
    candidates = []
    for y, x in zip(*np.where(mask)):
        if seen[y, x]:
            continue
        stack = deque([(y, x)])
        seen[y, x] = True
        xx = []
        yy = []
        while stack:
            a, b = stack.pop()
            yy.append(a)
            xx.append(b)
            for i, j in ((a - 1, b), (a + 1, b), (a, b - 1), (a, b + 1)):
                if 0 <= i < rows and 0 <= j < cols and mask[i, j] and not seen[i, j]:
                    seen[i, j] = True
                    stack.append((i, j))
        x0, x1, y0, y1 = min(xx), max(xx), min(yy), max(yy)
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if not (
            0 < x0 < x1 < cols - 1
            and 0 < y0 < y1 < rows - 1
            and 7 <= w <= 60
            and 0.78 < w / h < 1.25
        ):
            continue
        cx, cy = float(np.mean(xx)), float(np.mean(yy))
        if not mask[round(cy), round(cx)] and 0.33 < len(xx) / (w * h) < 0.83:
            candidates.append((cx, cy, w))
    if len(candidates) != 2:
        raise ValueError(
            f"Expected two complete ring marks; observed {len(candidates)}"
        )
    a, b = sorted(candidates)
    if (
        abs(a[1] - b[1]) > max(a[2], b[2]) * 0.4
        or abs(a[2] - b[2]) > max(a[2], b[2]) * 0.25
    ):
        raise ValueError("Ring pair geometry inconsistent")
    return np.array([a[:2], b[:2]])


def ruling(mask):
    fits = []
    for row in mask:
        edges = np.diff(np.r_[0, row.astype(int), 0])
        left, right = np.where(edges == 1)[0], np.where(edges == -1)[0]
        pick = (left > 0) & (right < len(row)) & ((right - left) <= 8)
        centers = (left[pick] + right[pick] - 1) / 2
        if len(centers) < 5:
            continue
        gaps = np.diff(centers)
        stride = np.median(gaps)
        if (stride <= 32 and len(centers) < 7) or not (
            5 <= stride <= 48 and np.max(np.abs(gaps - stride)) < stride * 0.24
        ):
            continue
        idx = np.arange(len(centers))
        slope, offset = np.polyfit(idx, centers, 1)
        res = float(np.sqrt(np.mean((centers - (slope * idx + offset)) ** 2)))
        if res < 0.60:
            fits.append((len(centers), float(slope), res))
    if len(fits) < 2:
        raise ValueError("No repeatable row of equally spaced micrometer divisions")
    longest = max(f[0] for f in fits)
    good = [f for f in fits if f[0] >= longest - 1]
    return {
        "pitch_px": float(np.median([f[1] for f in good])),
        "divisions": longest - 1,
        "residual_px": float(np.median([f[2] for f in good])),
    }


def observe(pixels):
    mask = dark_mask(pixels)
    pair = ring_pair(mask)
    details = ruling(mask)
    return {
        **details,
        "center_px": pair.mean(axis=0).tolist(),
        "rings_px": pair.tolist(),
        "spacing_px": math.dist(pair[0], pair[1]),
    }
