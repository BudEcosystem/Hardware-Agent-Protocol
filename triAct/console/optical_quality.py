"""Acquisition quality of a stationary, high-contrast *ruled inert reference*.

The score is local Michelson modulation divided by 20–80% edge width in
native photosite pitches. It compares acquisitions of the same registered
field. It does not infer pupil fill, numerical aperture or condenser height.
"""

import math

import numpy as np

from .camera_focus import native_photosites


def _decline(reason, **fields):
    return {
        "accepted": False,
        "score": 0.0,
        "uncertainty": 0.0,
        "reason": reason,
        **fields,
    }


def _aligned(image, angle):
    """Sample an oriented grid, retaining the valid extents of a rectangular sensor."""
    h, w = image.shape
    c, s = math.cos(angle), math.sin(angle)
    corner = np.array([[0, 0], [0, h - 1], [w - 1, 0], [w - 1, h - 1]])
    us, vs = corner @ [c, s], corner @ [-s, c]
    v, u = np.mgrid[
        math.floor(min(vs)) : math.ceil(max(vs)) + 1,
        math.floor(min(us)) : math.ceil(max(us)) + 1,
    ]
    x, y = c * u - s * v, s * u + c * v
    valid = (x >= -0.001) & (y >= -0.001) & (x <= w - 1 + 0.001) & (y <= h - 1 + 0.001)
    x = np.clip(x, 0, w - 1)
    y = np.clip(y, 0, h - 1)
    i = x.astype(int)
    j = y.astype(int)
    right = np.minimum(i + 1, w - 1)
    below = np.minimum(j + 1, h - 1)
    dx, dy = x - i, y - j
    result = (1 - dy) * ((1 - dx) * image[j, i] + dx * image[j, right]) + dy * (
        (1 - dx) * image[below, i] + dx * image[below, right]
    )
    return result, valid


def _edge(profile, column, sign, noise):
    """Interpolate a single monotone edge between its local dark and light support."""
    radius = 5
    segment = profile[column - radius : column + radius + 1] * sign
    low_at = int(np.argmin(segment[: radius + 1]))
    high_at = radius + int(np.argmax(segment[radius:]))
    if high_at <= low_at:
        return None
    segment = segment[low_at : high_at + 1]
    delta = float(segment[-1] - segment[0])
    levels = abs(float(segment[0] + segment[-1]))
    if delta < max(5 * noise, 0.012) or delta < 0.06 * levels:
        return None
    # A second edge or oscillation in this transition invalidates the width.
    if np.sum(np.maximum(0, -np.diff(segment))) > 0.15 * delta:
        return None
    shape = np.maximum.accumulate((segment - segment[0]) / delta)
    cross = (
        np.interp([0.2, 0.5, 0.8], shape, np.arange(len(shape)))
        + low_at
        - radius
        + column
    )
    width = float(cross[2] - cross[0])
    if width < 0.50 or abs(cross[1] - column) > 1.8:
        return None
    return float(cross[1]), width, delta / max(levels, 1e-8)


def _target_fingerprint(image):
    """Spatial reference pattern after removing smooth illumination falloff.

    Filter in sensor coordinates before binning. Averaging the raw image
    directly can erase periodic bars and leave only the condenser shading.
    """
    h, w = image.shape
    radius = max(4, min(h, w) // 8)
    width = 2 * radius + 1
    padded = np.pad(image, radius, mode="reflect")
    integral = np.pad(padded, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    background = (
        integral[width:, width:]
        - integral[:-width, width:]
        - integral[width:, :-width]
        + integral[:-width, :-width]
    ) / width**2
    image = (image - background) / np.maximum(background, 0.02)
    ny, nx = min(h, 91), min(w, 97)
    y = np.linspace(0, h, ny + 1, dtype=int)
    x = np.linspace(0, w, nx + 1, dtype=int)
    cells = np.add.reduceat(np.add.reduceat(image, y[:-1], axis=0), x[:-1], axis=1)
    cells /= np.diff(y)[:, None] * np.diff(x)[None, :]
    return (
        np.round((cells - cells.mean()) / max(float(cells.std()), 0.001), 2)
        .ravel()
        .tolist()
    )


def _measure(raw, span, fourcc, box):
    signal = raw / span
    color = fourcc != "YYYY"
    phases = (
        [signal[i::2, j::2] for i in range(2) for j in range(2)] if color else [signal]
    )
    black = max(float(np.mean(p <= 0.005)) for p in phases)
    white = max(float(np.mean(p >= 0.995)) for p in phases)
    diagnostics = dict(
        roi=list(box),
        fourcc=fourcc,
        mean_fraction=float(np.mean(signal)),
        black_clip_fraction=black,
        white_clip_fraction=white,
    )
    if max(black, white) > 0.015:
        return _decline(
            "One or more photosite phases clips at a sensor rail", **diagnostics
        )
    # One observation per intact colour-filter cell. Normalize phase response
    # on the white background before combining, never difference unlike sites.
    if color:
        gains = np.array([np.percentile(p, 85) for p in phases])
        image = np.mean(
            [
                p * float(np.median(gains)) / max(g, 0.001)
                for p, g in zip(phases, gains)
            ],
            axis=0,
        )
    else:
        image = signal
    step = 2 if color else 1
    low, high = np.percentile(image, [1, 99])
    residual = (image[1:, 1:] - image[:-1, 1:] - image[1:, :-1] + image[:-1, :-1]) / 2
    noise = max(
        0.4 / span, float(np.median(abs(residual - np.median(residual)))) / 0.67449
    )
    diagnostics.update(
        noise_fraction=noise,
        field_modulation=float((high - low) / max(0.001, high + low)),
    )
    if (
        high - low < max(8 / span, 8 * noise, 0.02)
        or diagnostics["field_modulation"] < 0.09
    ):
        return _decline(
            "Dark and light target regions are indistinct relative to noise",
            **diagnostics,
        )

    # Find the dominant straight rulings. Gaussian-like smoothing is used only
    # to choose direction; the edge profiles below use the unsmoothed samples.
    extended = np.pad(image, 1, mode="edge")
    smooth = (extended[1:-1, :-2] + 2 * image + extended[1:-1, 2:]) / 4
    v = np.pad(smooth, ((1, 1), (0, 0)), mode="edge")
    smooth = (v[:-2] + 2 * smooth + v[2:]) / 4
    gy, gx = np.gradient(smooth)
    magnitude = np.hypot(gx, gy)
    keep = magnitude >= max(
        float(np.percentile(magnitude, 78)), 0.025 * (high - low), 2 * noise
    )
    if keep.sum() < 25:
        return _decline("Too few resolved gradients on the reference", **diagnostics)
    theta = np.arctan2(gy[keep], gx[keep]) % math.pi
    bins = 36
    hist, edges = np.histogram(
        theta, bins=bins, range=(0, math.pi), weights=magnitude[keep]
    )
    smoothed = sum(np.roll(hist, k) for k in (-2, -1, 0, 1, 2))
    center = edges[smoothed.argmax()] + math.pi / (2 * bins)
    choose = np.abs(np.angle(np.exp(2j * (theta - center)))) < math.radians(31)
    dominance = float(magnitude[keep][choose].sum() / magnitude[keep].sum())
    diagnostics["aligned_gradient_fraction"] = dominance
    if dominance < 0.47:
        return _decline(
            "Texture lacks a dominant family of straight reference edges", **diagnostics
        )
    angle = float(
        np.angle(np.sum(magnitude[keep][choose] * np.exp(2j * theta[choose]))) / 2
    )
    aligned, valid = _aligned(image, angle)
    strip = max(6, min(21, aligned.shape[0] // 6))
    widths = []
    modulations = []
    medians = []
    locations = []
    signs = []
    for start in range(0, aligned.shape[0] - strip + 1, strip):
        span_rows = aligned[start : start + strip]
        mask = valid[start : start + strip].all(axis=0)
        good = np.flatnonzero(mask)
        if len(good) < 16:
            continue
        bands = np.array([p.mean(axis=0) for p in np.array_split(span_rows, 3, axis=0)])
        profile = np.median(bands, axis=0)
        grad = np.gradient(profile)
        strength = abs(grad)
        candidates = np.flatnonzero(
            (strength >= np.roll(strength, -1))
            & (strength > np.roll(strength, 1))
            & (strength > max(0.006, 1.5 * noise))
        )
        scores = []
        for col in candidates[
            (candidates >= good[0] + 5) & (candidates <= good[-1] - 5)
        ]:
            sign = 1 if grad[col] > 0 else -1
            probes = [_edge(p, col, sign, noise) for p in bands]
            if any(p is None for p in probes):
                continue
            pos, width, mod = np.array(probes).T
            if np.ptp(pos) > 0.95 or np.min(mod) < 0.58 * np.max(mod):
                continue
            width = float(np.median(width)) * step
            contrast = float(np.median(mod))
            widths.append(width)
            modulations.append(contrast)
            scores.append(contrast / width)
            locations.append(float(np.mean(pos)))
            signs.append(sign)
        if scores:
            medians.append(float(np.median(scores)))
    separated = []
    for x in sorted(locations):
        if not separated or x - separated[-1] > 2.2:
            separated.append(x)
    diagnostics.update(
        edge_count=len(widths),
        separated_edges=len(separated),
        strip_count=len(medians),
        edge_normal_deg=math.degrees(angle),
    )
    if (
        len(medians) < 2
        or len(widths) < 6
        or len(separated) < 3
        or min(signs.count(-1), signs.count(1)) < 2
    ):
        return _decline(
            "Insufficient repeated opposing edges across independent scan strips",
            **diagnostics,
        )
    score = float(np.median(medians))
    # Descriptive spatial variation, not a confidence interval for optical resolution.
    spread = float(np.median(np.abs(np.array(medians) - score))) * 1.4826
    uncertainty = max(0.01 * score, spread)
    return dict(
        accepted=True,
        score=score,
        uncertainty=uncertainty,
        reason="Repeated straight target edges resolve dark and light plateaus",
        median_edge_width_px=float(np.median(widths)),
        median_edge_modulation=float(np.median(modulations)),
        target_fingerprint=_target_fingerprint(image),
        **diagnostics,
    )


def measure_target_quality(path, meta):
    """Read a camera-native NPY; malformed metadata or pixel provenance raises ValueError."""
    raw, span, box = native_photosites(path, meta)
    result = _measure(raw, span, meta["fourcc"], box)
    result["native_source"] = {
        key: meta.get(key)
        for key in (
            "camera_id",
            "serial",
            "stream_epoch",
            "valid_bits",
            "width",
            "height",
        )
    }
    result["frame_id"] = meta.get("frame_id")
    return result


def target_correlation(first_observation, second_observation):
    """Fixed-location Pearson similarity of two target thumbnails; invalid evidence returns zero."""
    first, second = first_observation, second_observation
    if not (first.get("accepted") and second.get("accepted")):
        return 0.0
    if any(first.get(k) != second.get(k) for k in ("native_source", "fourcc", "roi")):
        return 0.0
    a = np.asarray(first.get("target_fingerprint", []), float)
    b = np.asarray(second.get("target_fingerprint", []), float)
    if (
        a.ndim != 1
        or a.shape != b.shape
        or a.size < 4
        or not (np.isfinite(a).all() and np.isfinite(b).all())
    ):
        return 0.0
    a = a - a.mean()
    b = b - b.mean()
    norm = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.clip(np.dot(a, b) / norm, -1, 1)) if norm > 1.0e-9 else 0.0


def summarize_target_quality(observations):
    """Require independent repeat evidence on the same registered target and camera."""
    if len(observations) < 2:
        return _decline("At least two independent captures are required")
    if any(not s["accepted"] for s in observations):
        return _decline(
            "A repeat was rejected: "
            + next(s["reason"] for s in observations if not s["accepted"])
        )
    first = observations[0]
    if any(
        any(s[k] != first[k] for k in ("native_source", "fourcc", "roi"))
        for s in observations
    ):
        return _decline("Camera identity, source format or analysis area changed")
    ids = [s["frame_id"] for s in observations]
    if any(i is None for i in ids) or len(set(ids)) != len(ids):
        return _decline("Independent camera frame identifiers are required")
    correlations = [target_correlation(first, s) for s in observations[1:]]
    if min(correlations) < 0.90:
        return _decline(
            "Repeated captures do not register to the same target structure",
            minimum_repeat_correlation=min(correlations),
        )
    scores = np.asarray([s["score"] for s in observations], float)
    score = float(np.median(scores))
    uncertainty = max(
        float(np.max(abs(scores - score))), max(s["uncertainty"] for s in observations)
    )
    if uncertainty > 0.30 * score:
        return _decline(
            "Independent target-edge scores disagree or vary excessively",
            score=score,
            uncertainty=uncertainty,
        )
    return dict(
        accepted=True,
        score=score,
        uncertainty=uncertainty,
        reason="Independent captures agree on the same registered target edges",
        repeats=len(observations),
        minimum_repeat_correlation=min(correlations),
        median_edge_width_px=float(
            np.median([s["median_edge_width_px"] for s in observations])
        ),
        median_edge_modulation=float(
            np.median([s["median_edge_modulation"] for s in observations])
        ),
    )
