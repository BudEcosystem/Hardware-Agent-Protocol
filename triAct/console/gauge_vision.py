"""In-field measurement of two etched annuli against a baseline-connected ruled scale.

Locations are native (column, row) photosite centres, with (0, 0) the first stored
sample. The reported length is the component along the measured ruling direction.
One scale direction does not calibrate 2-D metric, distortion or local slide flatness.
A uniformly omitted family of minor ticks is intrinsically ambiguous without the
commissioned artifact's graduation layout. No nominal ring distance enters the fit.
"""

import math

import numpy as np

from .camera_focus import CAMERA_FIELDS, native_photosites


class Unresolved(ValueError):
    """A valid native acquisition contains insufficient target evidence."""


def _sample(a, x, y):
    """Bilinear interpolation for metrology after contrast correction; outside is NaN."""
    h, w = a.shape
    outside = (x < 0) | (y < 0) | (x > w - 1) | (y > h - 1)
    x, y = np.clip(x, 0, w - 1), np.clip(y, 0, h - 1)
    col, row = x.astype(int), y.astype(int)
    nx, ny = np.minimum(col + 1, w - 1), np.minimum(row + 1, h - 1)
    dx, dy = x - col, y - row
    val = (1 - dy) * ((1 - dx) * a[row, col] + dx * a[row, nx]) + dy * (
        (1 - dx) * a[ny, col] + dx * a[ny, nx]
    )
    return np.where(outside, np.nan, val)


def _background(a):
    # A local clear-glass estimate for each CFA phase, preserving native pixel locations.
    h, w = a.shape
    ys = np.linspace(0, h, max(2, h // 32 + 1), dtype=int)
    xs = np.linspace(0, w, max(2, w // 32 + 1), dtype=int)
    levels = [
        [np.percentile(a[t:b, start:r], 80) for start, r in zip(xs, xs[1:])]
        for t, b in zip(ys, ys[1:])
    ]
    xc, yc = (xs[1:] + xs[:-1] - 1) / 2, (ys[1:] + ys[:-1] - 1) / 2
    rows = np.array([np.interp(np.arange(w), xc, row) for row in levels])
    return np.array([np.interp(np.arange(h), yc, col) for col in rows.T]).T


def _contrast(raw, span, fourcc):
    step = 1 if fourcc == "YYYY" else 2
    depth = np.empty(raw.shape)
    for y in range(step):
        for x in range(step):
            p = raw[y::step, x::step] / span
            if np.mean(p >= 0.995) > 0.012 or np.mean(p <= 0.005) > 0.012:
                raise Unresolved("Clipped photosites on a sensor phase.")
            background = _background(p)
            if min(background.ravel()) < 0.055:
                raise Unresolved("Insufficient transmitted light on a sensor phase.")
            depth[y::step, x::step] = 1 - p / background
    # Robust differences within each CFA phase measure clear-field read noise.
    chunks = [
        np.diff(depth[y::step, x::step], axis=1).ravel()
        for y in range(step)
        for x in range(step)
    ]
    noise = max(float(np.median(abs(c - np.median(c)))) / 0.9539 for c in chunks)
    hist, edges = np.histogram(np.clip(depth, 0, 1), bins=160, range=(0, 1))
    p = hist / hist.sum()
    weight = p.cumsum()
    mean = (p * edges[1:]).cumsum()
    denom = weight * (1 - weight)
    otsu = np.divide(
        (mean[-1] * weight - mean) ** 2,
        denom,
        out=np.zeros_like(mean),
        where=denom > 1e-7,
    )
    threshold = max(0.09, 7 * noise, float(edges[np.argmax(otsu) + 1]))
    return depth, threshold, noise


def _components(mask):
    """Label sparse ink as horizontal runs, including diagonal connectivity."""
    rows, width = mask.shape
    used = {}
    components = {}
    previous = []
    serial = 0
    for y in range(rows):
        edge = np.diff(np.r_[False, mask[y], False].astype(np.int8))
        current = []
        cursor = 0
        for start, r in zip(np.where(edge == 1)[0], np.where(edge == -1)[0]):
            while cursor < len(previous) and previous[cursor][1] < start:
                cursor += 1
            neighbors = set()
            for i in range(cursor, len(previous)):
                pl, _, tag = previous[i]
                if pl > r:
                    break
                while tag in used:
                    tag = used[tag]
                neighbors.add(tag)
            if neighbors:
                tag = min(neighbors)
                for n in neighbors - {tag}:
                    used[n] = tag
                    components[tag].extend(components.pop(n))
            else:
                serial += 1
                tag = serial
                components[tag] = []
            components[tag].append((y, start, r))
            current.append((start, r, tag))
        previous = current
    for runs in components.values():
        if len(runs) < 5 or sum(r - start for _, start, r in runs) < 25:
            continue
        x = np.concatenate([np.arange(start, r) for _, start, r in runs])
        y = np.repeat([row for row, _, _ in runs], [r - start for _, start, r in runs])
        yield np.column_stack((x, y))


def _circle(points):
    # Center before the linear fit to avoid squaring large absolute pixel locations.
    origin = points.mean(axis=0)
    xy = points - origin
    equation = np.column_stack((2 * xy, np.ones(len(xy))))
    cx, cy, const = np.linalg.lstsq(equation, np.sum(xy**2, axis=1), rcond=None)[0]
    center = origin + [cx, cy]
    radius = math.sqrt(max(0.0, const + cx**2 + cy**2))
    error = np.linalg.norm(points - center, axis=1) - radius
    return center, radius, float(np.sqrt(np.mean(error**2)))


def _ring(points, depth, noise):
    low, high = points.min(axis=0), points.max(axis=0)
    w, h = high - low + 1
    if not (
        10 <= min(w, h) and max(w, h) <= min(depth.shape) / 3 and 0.80 <= w / h <= 1.25
    ):
        return None
    origin = points.mean(axis=0)
    radius = (w + h) / 4
    theta = np.arange(36) * (math.tau / 36)
    unit = np.column_stack((np.cos(theta), np.sin(theta)))
    rr = np.arange(0, 1.43 * radius + 0.25, 0.25)
    a = _sample(
        depth, origin[0] + unit[:, 0, None] * rr, origin[1] + unit[:, 1, None] * rr
    )
    if not np.isfinite(a).all():
        return None
    # A complete annulus has a clear core, a dark wall and clear surroundings
    # in every direction. Interpolate both half-contrast edges of each wall.
    dark_at = np.argmax(a[:, (rr >= 0.32 * radius) & (rr <= 1.08 * radius)], axis=1)
    dark_at += np.searchsorted(rr, 0.32 * radius)
    peak = a[np.arange(len(a)), dark_at]
    core = np.median(a[:, rr <= 0.18 * radius], axis=1)
    exterior = np.median(a[:, rr >= 1.23 * radius], axis=1)
    contrast = np.minimum(peak - core, peak - exterior)
    if (
        min(contrast) < max(0.14, 8 * noise)
        or max(np.percentile(core, 95), np.percentile(exterior, 95)) > 0.18
    ):
        return None
    inner, outer = [], []
    for line, i, lo, hi, p in zip(a, dark_at, core, exterior, peak):
        half_in, half_out = (p + lo) / 2, (p + hi) / 2
        pre = np.where(line[:i] < half_in)[0]
        post = np.where(line[i + 1 :] < half_out)[0]
        if not len(pre) or not len(post):
            return None
        left, right = pre[-1], i + 1 + post[0]
        inner.append(
            rr[left] + 0.25 * (half_in - line[left]) / (line[left + 1] - line[left])
        )
        outer.append(
            rr[right]
            - 0.25 * (half_out - line[right]) / (line[right - 1] - line[right])
        )
    inner_c, inner_r, inner_e = _circle(origin + unit * np.array(inner)[:, None])
    outer_c, outer_r, outer_e = _circle(origin + unit * np.array(outer)[:, None])
    mismatch = float(np.linalg.norm(inner_c - outer_c))
    if not (
        inner_r >= 2
        and 0.27 <= inner_r / outer_r <= 0.78
        and min(np.array(outer) - inner) >= 1.5
        and max(inner_e, outer_e) <= max(0.43, 0.04 * outer_r)
        and mismatch <= max(0.57, 0.055 * outer_r)
    ):
        return None
    center = (inner_c + outer_c) / 2
    return dict(
        center_px=center.tolist(),
        inner_radius_px=inner_r,
        outer_radius_px=outer_r,
        radial_rms_px=max(inner_e, outer_e),
        inner_outer_center_delta_px=mismatch,
        center_u_px=math.hypot(
            1 / math.sqrt(12), mismatch / 2, max(inner_e, outer_e) / 3
        ),
        min_wall_contrast=float(min(contrast)),
        angular_rays=len(a),
    )


def _ring_phases(ring, depth, raw, span, fourcc, noise):
    """Verify local mark-to-core contrast on actual sites of every colour phase."""
    x, y = ring["center_px"]
    inner, outer = ring["inner_radius_px"], ring["outer_radius_px"]
    side = math.ceil(outer + 1)
    top, left = math.floor(y) - side, math.floor(x) - side
    yy, xx = np.mgrid[top : top + 2 * side + 2, left : left + 2 * side + 2]
    radius = np.hypot(xx - x, yy - y)
    wall = abs(radius - (inner + outer) / 2) < 0.27 * (outer - inner)
    core = radius < 0.75 * inner
    cell = 1 if fourcc == "YYYY" else 2
    contrasts = []
    for py in range(cell):
        for px in range(cell):
            phase = (yy % cell == py) & (xx % cell == px)
            core_sites, wall_sites = phase & core, phase & wall
            if min(core_sites.sum(), wall_sites.sum()) < 2:
                raise Unresolved(
                    "The ring wall and core are unresolved on a photosite phase."
                )
            wall_raw = raw[yy[wall_sites], xx[wall_sites]]
            core_raw = raw[yy[core_sites], xx[core_sites]]
            if (
                np.mean(wall_raw <= 0.002 * span) > 0.1
                or np.mean(core_raw >= 0.998 * span) > 0.1
            ):
                raise Unresolved("A ring wall or core is locally clipped.")
            contrast = float(
                np.median(depth[yy[wall_sites], xx[wall_sites]])
                - np.median(depth[yy[core_sites], xx[core_sites]])
            )
            if contrast < max(0.13, 8 * noise):
                raise Unresolved(
                    "Ring contrast was not independently resolved on every photosite phase."
                )
            contrasts.append(contrast)
    return contrasts


def _tick_row(profile, s, threshold):
    on = np.isfinite(profile) & (profile > threshold)
    edge = np.diff(np.r_[False, on, False].astype(int))
    centers, widths = [], []
    for start, r in zip(np.flatnonzero(edge == 1), np.flatnonzero(edge == -1)):
        if (
            start < 2
            or r > len(s) - 2
            or not np.isfinite(profile[[start - 1, r]]).all()
        ):
            continue
        left = s[start - 1] + (threshold - profile[start - 1]) / (
            profile[start] - profile[start - 1]
        ) * (s[start] - s[start - 1])
        right = s[r] - (threshold - profile[r]) / (profile[r - 1] - profile[r]) * (
            s[r] - s[r - 1]
        )
        centers.append((left + right) / 2)
        widths.append(right - left)
    return np.asarray(centers), np.asarray(widths)


def _baseline_axes(points):
    origin = points.mean(axis=0)
    centered = points - origin
    eig, vec = np.linalg.eigh(centered.T @ centered)
    if eig[-1] < 5 * max(1, eig[0]):
        return
    u = vec[:, 1]
    if u[np.argmax(abs(u))] < 0:
        u = -u
    v = np.array([-u[1], u[0]])
    s, t = centered @ u, centered @ v
    if np.ptp(s) < 50:
        return
    # Refine PCA orientation on the continuous edge of the supporting baseline.
    # PCA alone tilts toward an asymmetric population of long graduations.
    bins = ((s - min(s)) / 2).astype(int)
    for sign in (-1, 1):
        ts = sign * t
        ledge = np.full(max(bins) + 1, np.inf)
        np.minimum.at(ledge, bins, ts)
        sc = np.arange(len(ledge)) * 2 + 1 + min(s)
        use = np.isfinite(ledge)
        use[:2] = use[-2:] = False
        if sum(use) < 20:
            continue
        for _ in range(3):
            m, b = np.polyfit(sc[use], ledge[use], 1)
            err = abs(ledge - m * sc - b)
            allowed = max(0.8, 2 * np.median(err[use]))
            use &= err <= allowed
        if sum(use) < 0.75 * len(sc) or np.sqrt(np.mean(err[use] ** 2)) > 0.58:
            continue
        norm = math.hypot(1, m)
        yield (
            origin + sign * b * v,
            (u + sign * m * v) / norm,
            (sign * v - m * u) / norm,
        )


def _ruling(points, depth, threshold, noise):
    for p, u, v in _baseline_axes(points):
        sxy, txy = (points - p) @ u, (points - p) @ v
        s = np.arange(min(sxy) - 1, max(sxy) + 1, 0.5)
        ts = np.arange(-1, min(max(txy) + 2, np.ptp(sxy) * 0.4), 0.75)
        if len(ts) < 8:
            continue
        values = _sample(
            depth,
            p[0] + s * u[0] + ts[:, None] * v[0],
            p[1] + s * u[1] + ts[:, None] * v[1],
        )
        occupancy = np.mean(values > threshold, axis=1)
        base = np.flatnonzero((occupancy > 0.88) & (ts <= max(4, 0.12 * max(txy))))
        if not len(base):
            continue
        main = base[np.argmax(occupancy[base])]
        measurements = []
        counts = np.zeros(len(ts), dtype=int)
        for i in range(main + 1, len(ts)):
            row = values[i]
            if not 0.025 < occupancy[i] < 0.68:
                continue
            x, width = _tick_row(row, s, threshold)
            # Count even irregular rows to prevent a row of only long ticks
            # from becoming a substitute scale when a short tick went missing.
            if len(x):
                counts[i] = np.count_nonzero(width >= 1.15)
            if len(x) < 7:
                continue
            gap = np.diff(x)
            pitch = float(np.median(gap))
            if (
                pitch < 7.75
                or min(width) < 1.4
                or max(width) > 0.54 * pitch
                or max(abs(gap - pitch)) > max(0.75, 0.105 * pitch)
            ):
                continue
            y_on = np.interp(x, s, row)
            off = np.interp((x[:-1] + x[1:]) / 2, s, row)
            if min(y_on) - max(off) < max(0.14, 8 * noise):
                continue
            measurements.append((i, x, width))
        if not measurements:
            continue
        n = max(len(x) for _, x, _ in measurements)
        # A single tangential cut at the edge of the continuous baseline can
        # fragment that edge. A real additional graduation persists across depth.
        if np.any(np.minimum(counts[1:], counts[:-1]) > n + 1):
            continue
        # Crop-edge changes can lose a terminal graduation. Only use rows
        # with the identical complete graduation set and a continuous depth interval.
        groups = []
        for row in measurements:
            i, x, _ = row
            if len(x) != n:
                continue
            if (
                not groups
                or groups[-1][-1][0] + 1 != i
                or max(abs(groups[-1][-1][1] - x)) > 0.9
            ):
                groups.append([])
            groups[-1].append(row)
        group = max(groups, key=len)
        if len(group) < 3:
            continue
        centers = np.median([r[1] for r in group], axis=0)
        widths = np.median([r[2] for r in group], axis=0)
        idx = np.arange(n) - (n - 1) / 2
        pitch = float(np.dot(centers, idx) / np.dot(idx, idx))
        error = centers - (centers.mean() + pitch * idx)
        rms = float(np.sqrt(np.mean(error**2)))
        if rms > max(0.35, 0.026 * pitch) or max(abs(error)) > max(0.65, 0.065 * pitch):
            continue
        # Put all centers on the observed baseline centerline so the independent
        # captures can compare actual landmark positions, not only periodicity.
        baseline_t = float(np.mean(ts[base]))
        xy = p + centers[:, None] * u + baseline_t * v
        return dict(
            pitch_px=pitch,
            pitch_u_px=math.hypot(1 / math.sqrt(12), rms) / math.sqrt(float(idx @ idx)),
            tick_centers_px=xy.tolist(),
            axis=u.tolist(),
            count=n,
            fit_rms_px=rms,
            tick_width_px=float(np.median(widths)),
            sampled_rows=len(group),
            supported_depth_px=(len(group) - 1) * 0.75,
        )
    return None


def observe(path, meta):
    """Read one installed native .npy and camera record; malformed provenance raises ValueError."""
    raw, span, roi = native_photosites(path, meta)
    result = dict(
        accepted=False,
        roi_xywh=roi,
        frame_id=meta.get("frame_id"),
        sha256=meta["sha256"],
        camera={k: meta.get(k) for k in CAMERA_FIELDS},
    )
    try:
        depth, thr, noise = _contrast(raw, span, meta["fourcc"])
        rings, scales = [], []
        for pts in _components(depth > thr):
            ring = _ring(pts, depth, noise)
            if ring:
                rings.append(ring)
            else:
                scale = _ruling(pts, depth, thr, noise)
                if scale:
                    scales.append(scale)
        result.update(
            ring_count=len(rings),
            ruling_count=len(scales),
            contrast_threshold=thr,
            noise_fraction=noise,
        )
        if len(rings) != 2 or len(scales) != 1:
            raise Unresolved(
                "Require exactly two complete annuli and one resolved baseline-connected ruling."
            )
        ruling = scales[0]
        axis = np.asarray(ruling["axis"])
        rings.sort(key=lambda r: np.dot(r["center_px"], axis))
        a, b = rings
        if any(
            abs(1 - a[k] / b[k]) > 0.20 for k in ("inner_radius_px", "outer_radius_px")
        ):
            raise Unresolved("Ring radii are inconsistent with a matched etched pair.")
        offset = np.asarray(roi[:2])
        for r in rings:
            r["phase_contrast"] = _ring_phases(
                r, depth, raw, span, meta["fourcc"], noise
            )
            r["center_px"] = (np.asarray(r["center_px"]) + offset).tolist()
        ticks = np.asarray(ruling["tick_centers_px"]) + offset
        ruling["tick_centers_px"] = ticks.tolist()
        pair = np.array([r["center_px"] for r in rings])
        delta = pair[1] - pair[0]
        axial = float(delta @ axis)
        transverse = float(delta @ np.array([-axis[1], axis[0]]))
        if abs(transverse) > max(0.85, 0.06 * axial):
            raise Unresolved(
                "Ring separation is oblique to the only calibrated ruling direction."
            )
        endpoints = pair @ axis
        scale_span = ticks @ axis
        if min(endpoints) < min(scale_span) or max(endpoints) > max(scale_span):
            raise Unresolved("Ring pair extends beyond the measured graduation span.")
        result.update(
            accepted=True,
            reason="Two annuli and a local graduation series resolved.",
            rings_px=pair.tolist(),
            rings=rings,
            spacing_px=float(np.linalg.norm(delta)),
            axial_spacing_px=axial,
            transverse_px=transverse,
            pitch_px=ruling["pitch_px"],
            tick_centers_px=ticks.tolist(),
            ruling=ruling,
        )
    except Unresolved as exc:
        result["reason"] = str(exc)
    return result


def measure(observations, *, division_um, division_uncertainty_um):
    """Combine independent fixed-pose captures; division uncertainty is standard (one sigma).

    The half-photosite rectangular allowance, edge/scale fit and certified pitch
    are common terms and do not shrink with more exposures. Frame-to-frame scatter
    enters as standard error of the mean. This is a conditional measurement estimate,
    not a coverage guarantee or a correction for unmeasured optical systematics.
    """
    for v in (division_um, division_uncertainty_um):
        if type(v) not in (float, int) or not math.isfinite(v):
            raise ValueError(
                "The division and its standard uncertainty must be finite micrometres."
            )
    if division_um <= 0 or not 0 < division_uncertainty_um < division_um:
        raise ValueError(
            "Require a positive certified pitch and positive, smaller standard uncertainty."
        )

    def decline(reason):
        return dict(accepted=False, reason=reason)

    if len(observations) < 3:
        return decline("At least three independent native frames are required.")
    for o in observations:
        if not o.get("accepted"):
            return decline(
                "An exposure was inconclusive: "
                + o.get("reason", "incomplete evidence")
            )
    first = observations[0]
    for k in ("frame_id", "sha256"):
        values = [o.get(k) for o in observations]
        if not all(values) or len(set(values)) != len(values):
            return decline(
                "Independent frame identities and pixel digests are required."
            )
    pitch0 = first["pitch_px"]
    limit = min(1.2, max(0.8, 0.065 * pitch0))
    for o in observations[1:]:
        if o["camera"] != first["camera"] or o["roi_xywh"] != first["roi_xywh"]:
            return decline(
                "Camera, sampling format, acquisition settings or analysis field changed."
            )
        for k in ("rings_px", "tick_centers_px"):
            a, b = np.asarray(first[k]), np.asarray(o[k])
            if a.shape != b.shape or np.max(np.linalg.norm(a - b, axis=1)) > limit:
                return decline(
                    "Resolved landmarks did not remain registered in native sensor coordinates."
                )
        if abs(o["pitch_px"] - pitch0) > min(0.18, 0.012 * pitch0):
            return decline("Fitted graduation pitch changed across repeat exposures.")
    ratios = np.asarray([o["axial_spacing_px"] / o["pitch_px"] for o in observations])
    mean = float(np.mean(ratios))
    if np.ptp(ratios) * pitch0 > 1:
        return decline(
            "Repeat centre-separation ratios disagree by more than a native pixel."
        )
    # A common axis-angle uncertainty contributes only through the transverse residual.
    us = []
    for o, ratio in zip(observations, ratios):
        r = o["ruling"]
        pitch = r["pitch_px"]
        u_angle = 1 / math.sqrt(6) / ((r["count"] - 1) * pitch)
        u_len = math.hypot(
            *(ring["center_u_px"] for ring in o["rings"]), o["transverse_px"] * u_angle
        )
        us.append(division_um * math.hypot(u_len, ratio * r["pitch_u_px"]) / pitch)
    terms = dict(
        image_fit_um=max(us),
        repeat_mean_um=float(
            division_um * np.std(ratios, ddof=1) / math.sqrt(len(ratios))
        ),
        certified_pitch_um=mean * division_uncertainty_um,
    )
    return dict(
        accepted=True,
        reason="Stationary native frames support the in-field ruling-axis measurement.",
        spacing_um=mean * division_um,
        uncertainty_um=math.hypot(*terms.values()),
        uncertainty_terms=terms,
        metric="center separation projected on observed graduation axis",
        ratios_divisions=ratios.tolist(),
        division_um=division_um,
        division_uncertainty_um=division_uncertainty_um,
        frame_ids=[o["frame_id"] for o in observations],
        frame_count=len(observations),
    )
