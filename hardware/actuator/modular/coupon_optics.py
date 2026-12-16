"""Recover optical sag from calibrated side-view coupon images and exercise sensor fault cases."""

import csv
from functools import lru_cache
import json

import cv2
import numpy as np

from coupon_benchmark import response
from coupon_fit import ERROR, FIELDS, OUT, fit, nominal_profiles, read_rows, schedule

cv2.setNumThreads(1)
DATUM = np.array([(x, z) for z in (-11, 11) for x in (-60, 0, 60)], dtype=float)
SCALE = np.array([(-10, -8.5), (10, -8.5)], dtype=float)
HEIGHT, WIDTH = 300, 1280


def project(h, xy):
    return cv2.perspectiveTransform(
        np.asarray(xy, dtype=np.float64).reshape(1, -1, 2), h
    ).reshape(-1, 2)


def render(x, curve, radius, seed, *, depth_scale=1.0, missing=False):
    rng = np.random.default_rng(seed)
    skew = rng.uniform(-0.012, 0.012)
    h = np.array(
        [
            [9.2, skew * 9, 639 + rng.uniform(-3, 3)],
            [-skew * 9, 9.15, 150 + rng.uniform(-3, 3)],
            [rng.uniform(-0.00015, 0.00015), 0.00012, 1.0],
        ]
    )
    yy, xx = np.indices((HEIGHT, WIDTH), dtype=np.float32)
    xy = project(np.linalg.inv(h), np.stack([xx, yy], axis=-1))
    wx = xy[:, 0].reshape(xx.shape) / depth_scale
    wy = xy[:, 1].reshape(xx.shape) / depth_scale
    # Continue the stripe through the three contact stations onto the free tails.
    centre = np.interp(wx, x, curve)
    for mask, i, j in ((wx < x[0], 0, 1), (wx > x[-1], -1, -2)):
        centre[mask] = curve[i] + (wx[mask] - x[i]) * (curve[j] - curve[i]) / (
            x[j] - x[i]
        )
    rel = wy - centre
    rad = np.interp(wx, x, radius)
    background = 158 + 9 * xx / WIDTH + 4 * np.cos(0.018 * wx)
    level = np.where(abs(rel) < rad, 53 + 11 * np.cos(rel / rad), background)
    frame = np.repeat(level[:, :, None], 3, axis=2)
    stripe = 148 * np.exp(-0.5 * (rel / 0.105) ** 2)
    if missing:
        stripe[abs(wx) < 4] = 0
    frame[:, :, 1] += stripe

    def dots(coords, color):
        for px, py in project(h, coords):
            ix, iy = round(px), round(py)
            patch = frame[iy - 8 : iy + 9, ix - 8 : ix + 9]
            grid = np.indices(patch.shape[:2])
            alpha = np.exp(
                -0.5
                * (
                    ((grid[1] + ix - 8 - px) / 2.6) ** 2
                    + ((grid[0] + iy - 8 - py) / 2.6) ** 2
                )
            )
            patch[:] = (
                patch * (1 - alpha[:, :, None]) + np.asarray(color) * alpha[:, :, None]
            )

    dots(DATUM, [230, 33, 231])
    dots(SCALE * depth_scale, [245, 34, 34])
    frame = cv2.GaussianBlur(frame.astype(np.float32), (5, 5), rng.uniform(0.48, 0.83))
    return np.clip(np.rint(frame + rng.normal(0, 1.2, frame.shape)), 0, 255).astype(
        np.uint8
    )


def markers(channel, count):
    n, labels, stats, _ = cv2.connectedComponentsWithStats(
        (channel > 30).astype(np.uint8)
    )
    centres = []
    for j in range(1, n):
        if not 20 <= stats[j, cv2.CC_STAT_AREA] <= 180:
            continue
        ys, xs = np.nonzero(labels == j)
        # Refine the symmetric spot peak continuously. A thresholded centroid varies
        # with subpixel phase as pixels enter or leave the connected component.
        x0, y0 = xs.mean(), ys.mean()
        x, y = xs - x0, ys - y0
        design = np.c_[np.ones_like(x), x, y, x * x, x * y, y * y]
        value = channel[ys, xs]
        beta = np.linalg.lstsq(
            design * value[:, None], np.log(value) * value, rcond=None
        )[0]
        curvature = np.array([[2 * beta[3], beta[4]], [beta[4], 2 * beta[5]]])
        if np.linalg.eigvalsh(curvature).max() >= 0:
            raise ValueError("unresolved calibration spot")
        peak = np.array([x0, y0]) - np.linalg.solve(curvature, beta[1:3])
        if np.linalg.norm(peak - [x0, y0]) > 1.5:
            raise ValueError("asymmetric calibration spot")
        centres.append(peak)
    if len(centres) != count:
        raise ValueError("missing or ambiguous calibration marks")
    return np.array(centres)


def measure(frame, left, nose, right):
    if not np.isfinite([left, nose, right]).all() or not left < nose < right:
        raise ValueError("invalid contact coordinates")
    blue, green, red = frame.astype(float).transpose(2, 0, 1)
    marks = markers(np.minimum(blue, red) - green, 6)
    upper, lower = np.array_split(marks[np.argsort(marks[:, 1])], 2)
    marks = np.vstack([upper[np.argsort(upper[:, 0])], lower[np.argsort(lower[:, 0])]])
    corners = [0, 2, 3, 5]
    h = cv2.getPerspectiveTransform(
        marks[corners].astype(np.float32), DATUM[corners].astype(np.float32)
    )
    datum_error = np.linalg.norm(
        project(h, marks[[1, 4]]) - DATUM[[1, 4]], axis=1
    ).max()
    if datum_error > 0.025:
        raise ValueError("calibration check points exceed 0.025 mm")
    witness = project(h, markers(blue - np.maximum(red, green), 2))
    scale_error = abs(np.linalg.norm(witness[0] - witness[1]) - 20)
    if scale_error > 0.04:
        raise ValueError("sample-plane scale error exceeds 0.04 mm over 20 mm")
    signal = green - np.maximum(red, blue)
    yy, xx = np.nonzero(signal > 15)
    xy = project(h, np.c_[xx, yy])
    ordinates = []
    for station in (left, nose, right):
        chosen = abs(xy[:, 0] - station) <= 1.6
        if chosen.sum() < 50 or np.ptp(xy[chosen, 0]) < 2.6:
            raise ValueError(
                f"insufficient centreline coverage at X{station:.2f} across {chosen.sum()} foreground pixels spanning {np.ptp(xy[chosen, 0]) if chosen.any() else 0:.3f} mm"
            )
        dx = xy[chosen, 0] - station
        design = np.c_[np.ones_like(dx), dx, dx**2]
        weight = np.sqrt(signal[yy[chosen], xx[chosen]])
        coeff = np.linalg.lstsq(
            design * weight[:, None], xy[chosen, 1] * weight, rcond=None
        )[0]
        if (
            np.sqrt(
                np.average((xy[chosen, 1] - design @ coeff) ** 2, weights=weight**2)
            )
            > 0.20
        ):
            raise ValueError("ambiguous optical centreline")
        ordinates.append(coeff[0])
    sag = ordinates[1] - np.interp(nose, [left, right], [ordinates[0], ordinates[2]])
    return dict(
        sag_mm=float(sag),
        datum_check_mm=float(datum_error),
        sample_plane_scale_error_mm=float(scale_error),
    )


@lru_cache
def reference(stage, L, start, travel):
    p = nominal_profiles()["motor-long"]
    shift = 3 * travel / L * (7 + p["radius_mm"])
    span = L - 2 * shift
    a = span / 2 + 0.07
    x, curve = response(
        p, stage, span, start + shift, a, travel, 5050.0, 7.9, return_curve=True
    )
    r = np.full_like(x, p["radius_mm"])
    if stage == "sleeved":
        r += np.interp(start + shift + x, *np.array(p["section_mm"]).T)
    return x - span / 2, curve, r, a - span / 2


def main():
    out = OUT / "optics"
    out.mkdir(exist_ok=True)
    rows = [
        r
        for r in read_rows(OUT / "synthetic-readings.csv")
        if r["specimen"] == "motor-long"
    ]
    profile = nominal_profiles()["motor-long"]
    observations = []
    for i, row in enumerate(rows):
        setup = next(
            s
            for s, _ in schedule(profile)
            if s["stage"] == row["stage"]
            and abs(s["span_mm"] - row["span_mm"]) < 7
            and abs(s["start_mm"] - row["start_mm"]) < 3.4
            and abs(s["travel_mm"] - row["displacement_mm"]) < 0.2
        )
        x, curve, r, a = reference(
            setup["stage"], setup["span_mm"], setup["start_mm"], setup["travel_mm"]
        )
        true = float(
            np.interp(a, x, curve) - np.interp(a, [x[0], x[-1]], [curve[0], curve[-1]])
        )
        image = render(x, curve, r, i + 135)
        # Only the external measured contact coordinates are supplied to the image reader.
        # The synthetic scene puts the measured span midpoint at the datum origin.
        left, right = -row["span_mm"] / 2, row["span_mm"] / 2
        nose = left + row["nose_from_left_mm"]
        try:
            witness = measure(image, left, nose, right)
        except ValueError as e:
            raise ValueError(f"specimen image {i} rejected: {e}") from e
        row["centerline_sag_mm"] = witness["sag_mm"]
        if i % 36 == 0:
            cv2.imwrite(str(out / f"specimen-{i:03d}.png"), image)
        observations.append(
            dict(
                row=i,
                contacts_x_mm=[left, nose, right],
                reference_sag_mm=true,
                **witness,
            )
        )
    with (out / "image-readings.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    fitted = fit(profile, rows)
    x, curve, r, a = reference("sleeved", 60, 8, 2.4)
    faults = {}
    for label, params in [
        ("missing-stripe", dict(missing=True)),
        ("depth-scale", dict(depth_scale=1.025)),
    ]:
        image = render(x, curve, r, 39, **params)
        cv2.imwrite(str(out / (label + ".png")), image)
        try:
            measure(image, x[0], a, x[-1])
        except ValueError as exc:
            faults[label] = str(exc)
    errors = np.array([s["sag_mm"] - s["reference_sag_mm"] for s in observations])
    report = dict(
        sensor_pixels=[WIDTH, HEIGHT],
        material="motor-long",
        frame_count=len(rows),
        max_sag_error_mm=abs(errors).max(),
        rms_sag_error_mm=np.sqrt(np.mean(errors**2)),
        failed_frames=faults,
        within_allocated_sag_error=bool(abs(errors).max() <= ERROR["sag_mm"]),
        image_fit=fitted,
        observations=observations,
    )
    (out / "image-check.json").write_text(json.dumps(report, indent=2) + "\n")
    assert (
        len(faults) == 2
        and fitted["passes_coupon_screen"]
        and report["within_allocated_sag_error"]
    )


if __name__ == "__main__":
    main()
