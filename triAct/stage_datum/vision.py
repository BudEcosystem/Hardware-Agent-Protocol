"""Calibrated planar pose of a coded rigid carriage against independently fixed marks."""

import math
import cv2
import numpy as np

DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)


def corners(center, side):
    return np.asarray(center, dtype=float) + side * np.array(
        [[-0.5, 0.5], [0.5, 0.5], [0.5, -0.5], [-0.5, -0.5]]
    )


def metric(image, transform):
    return cv2.perspectiveTransform(
        np.asarray(image, dtype=float).reshape(-1, 1, 2), transform
    ).reshape(-1, 2)


def decode(jpeg, p):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None or list(image.shape) != p["shape"]:
        raise ValueError("Native camera image dimensions do not match registration.")
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    params.cornerRefinementWinSize = 3
    detector = cv2.aruco.ArucoDetector(DICT, params)
    quads, found, _ = detector.detectMarkers(image)
    ids = [] if found is None else found.flatten().tolist()
    fixed = p["fixed_mm"]
    moving = p["carriage_mm"]
    if sorted(ids) != sorted(map(int, [*fixed, *moving])):
        raise ValueError("Missing, duplicate, or unregistered marker.")
    K, dist = np.array(p["intrinsic"]), np.array(p["distortion"])
    px = {str(i): q.reshape(4, 2).astype(float) for i, q in zip(ids, quads)}
    und = {
        i: cv2.undistortPoints(q.reshape(-1, 1, 2), K, dist, P=K).reshape(4, 2)
        for i, q in px.items()
    }
    for i, q in px.items():
        if np.linalg.norm(q - np.roll(q, 1, axis=0), axis=1).min() < p["min_side_px"]:
            raise ValueError("Marker sampling is below enrolled size.")
    fixed_world = {i: corners(xy, p["side_mm"]) for i, xy in fixed.items()}

    def fit(ids):
        src = np.vstack([und[i] for i in ids])
        dst = np.vstack([fixed_world[i] for i in ids])
        h, _ = cv2.findHomography(src, dst, method=0)
        if h is None or not np.isfinite(h).all():
            raise ValueError("Degenerate frame registration.")
        return h

    rms_bound = p["max_fit_mm"]
    holdout = max(
        np.linalg.norm(
            metric(und[i], fit([j for j in fixed if j != i])) - q, axis=1
        ).max()
        for i, q in fixed_world.items()
    )
    if holdout > p["max_holdout_mm"]:
        raise ValueError(
            "Held-out fixed landmark disagrees with independently surveyed plate."
        )
    drift = max(
        np.linalg.norm(px[i].mean(axis=0) - p["fixed_pixel_centers"][i]) for i in fixed
    )
    if drift > p["camera_drift_px"]:
        raise ValueError("Camera or fixed reference moved beyond its registered pose.")
    h = fit(fixed)
    fitted = max(
        np.linalg.norm(metric(und[i], h) - q, axis=1).max()
        for i, q in fixed_world.items()
    )
    if fitted > rms_bound:
        raise ValueError("Surveyed fixed references disagree in the same image.")
    dest = np.vstack([metric(und[i], h) for i in moving])
    src = np.vstack([corners(xy, p["side_mm"]) for xy in moving.values()])
    # Physical stage axes translate the whole tagged carrier. Keep rotation observable.
    a = src - src.mean(axis=0)
    b = dest - dest.mean(axis=0)
    u, _, v = np.linalg.svd(a.T @ b)
    rot = u @ v
    yaw = math.degrees(math.atan2(rot[0, 1], rot[0, 0]))
    if np.linalg.det(rot) < 0 or abs(yaw) > p["max_yaw_deg"]:
        raise ValueError(
            "Carriage target orientation differs from the registered stage."
        )
    delta = (dest - src).mean(axis=0)
    residual = float(np.linalg.norm(dest - src - delta, axis=1).max())
    if residual > rms_bound:
        raise ValueError("Carriage marker spacing or geometry is inconsistent.")
    if not np.isfinite(delta).all() or not all(
        l <= d <= r for (l, r), d in zip(p["read_bounds_mm"], delta)
    ):
        raise ValueError("Carriage outside surveyed reading range.")
    return dict(
        x_mm=float(delta[0]),
        y_mm=float(delta[1]),
        yaw_deg=yaw,
        holdout_mm=float(holdout),
        residual_mm=residual,
        fixed_residual_mm=float(fitted),
        camera_drift_px=float(drift),
        corners_px={i: q.tolist() for i, q in px.items()},
    )
