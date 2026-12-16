"""Refine a model's coarse camera coordinate using only the native exposure."""

from io import BytesIO
import math

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, maximum_filter


def refine(raw, coarse):
    with Image.open(BytesIO(raw)) as im:
        a = np.asarray(im, dtype=float)
    if a.shape != (48, 48) or not np.isfinite(a).all() or a.min() < 0 or a.max() > 4095:
        raise ValueError("invalid native microscope image")
    hold = dict(status="hold", x=0, y=0)
    if coarse["status"] != "located":
        return hold, dict(reason="model held")
    bg = float(np.median(a))
    noise = max(1.0, 1.4826 * float(np.median(abs(a - bg))))
    smooth = gaussian_filter(a - bg, 1.0)
    y, x = np.unravel_index(smooth.argmax(), a.shape)
    yy, xx = np.indices(a.shape)
    rr = (xx - x) ** 2 + (yy - y) ** 2
    main = float(smooth[y, x])
    other = (rr >= 64) & (smooth == maximum_filter(smooth, 9))
    rival = max(0.0, float(smooth[other].max(initial=0)))
    stats = dict(
        peak_over_noise=main / noise,
        peak_xy=[int(x), int(y)],
        second_to_first=rival / main if main > 0 else None,
    )
    if main < 8 * noise or rival >= 0.65 * main:
        return hold, dict(**stats, reason="weak or ambiguous peak")
    if min(x, y, 47 - x, 47 - y) < 5:
        return hold, dict(**stats, reason="truncated fitting window")
    local_bg = np.median(a[(rr >= 36) & (rr <= 64)])
    weights = np.where(rr <= 25, np.maximum(0, a - local_bg - 2 * noise), 0)
    if np.sum(weights > 0.15 * weights.max()) < 5:
        return hold, dict(**stats, reason="unresolved point or hot pixel")
    mass = weights.sum()
    xy = [float((axis * weights).sum() / mass) for axis in (xx, yy)]
    distance = math.dist(xy, [coarse["x"], coarse["y"]])
    stats.update(centroid_xy=xy, model_distance_px=distance)
    if distance > 5.0:
        return hold, dict(**stats, reason="model and native positions differ")
    return dict(status="located", x=xy[0], y=xy[1]), dict(**stats, reason="accepted")
