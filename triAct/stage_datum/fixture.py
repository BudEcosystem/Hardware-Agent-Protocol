"""Challenge fresh raster images of a surveyed planar fixture. No actuation or stage commands."""

import hashlib
import time
import cv2
import numpy as np
from .vision import DICT, corners

# Fixture uses the study's planes and IDs. Per-instrument calibration is mandatory for hardware.
from .layout import FIXED, MOVING, EYE, AIM, HEIGHT


def camera_pose(shift=(0.0, 0.0, 0.0), roll=0.0):
    eye = np.asarray(EYE, dtype=float) + shift
    forward = AIM - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    r = np.deg2rad(roll)
    axes = np.vstack(
        (
            right * np.cos(r) + down * np.sin(r),
            down * np.cos(r) - right * np.sin(r),
            forward,
        )
    )
    return cv2.Rodrigues(axes)[0], -axes @ eye


def project(points, p, pose):
    xyz = np.column_stack((points, np.full(len(points), HEIGHT)))
    return cv2.projectPoints(
        xyz, *pose, np.array(p["intrinsic"]), np.array(p["distortion"])
    )[0].reshape(-1, 2)


def profile():
    p = dict(
        schema="triact.stage-datum/1",
        source="fixture",
        reader_uid="fixture-stage-camera-01",
        mount_id="fixture-gemko-carriage-01",
        shape=[1200, 1600],
        side_mm=6.0,
        fixed_mm=dict(FIXED),
        carriage_mm=dict(MOVING),
        intrinsic=[[1256.25, 0.0, 800.0], [0.0, 1256.25, 600.0], [0.0, 0.0, 1.0]],
        distortion=[-0.07, 0.013, 0.0002, -0.0002, 0.0],
        min_side_px=17.0,
        max_fit_mm=0.25,
        max_holdout_mm=1.6,
        max_yaw_deg=0.7,
        camera_drift_px=18.0,
        radial_bound_mm=0.20,
        repeat_mm=0.11,
        read_bounds_mm=[[-9.25, 9.25], [-7.25, 7.25]],
    )
    p["fixed_pixel_centers"] = {
        i: project(corners(xy, p["side_mm"]), p, camera_pose()).mean(axis=0).tolist()
        for i, xy in p["fixed_mm"].items()
    }
    return p


def raster(p, xy, rng, *, pose=None, skip=(), extra=(), wrong=None, yaw=0):
    pose = camera_pose() if pose is None else pose
    h, w = p["shape"]
    image = np.full((h, w), 196, np.uint8)
    tags = [(False, k, v) for k, v in p["fixed_mm"].items()] + [
        (True, k, v) for k, v in p["carriage_mm"].items()
    ]
    tags += list(extra)
    origin = np.mean(list(p["carriage_mm"].values()), axis=0)
    r = np.deg2rad(yaw)
    rot = np.array([[np.cos(r), np.sin(r)], [-np.sin(r), np.cos(r)]])
    for movable, key, location in tags:
        if key in skip:
            continue
        edge = 224
        margin = 28
        ident = int(wrong.get(key, key) if wrong else key)
        marker = cv2.aruco.generateImageMarker(DICT, ident, edge)
        tile = cv2.copyMakeBorder(
            marker, margin, margin, margin, margin, cv2.BORDER_CONSTANT, value=246
        )
        side = p["side_mm"] * (edge + 2 * margin) / edge
        world = corners(location, side)
        if movable:
            world = (world - origin) @ rot + origin + xy
        quad = project(world, p, pose).astype(np.float32)
        x0, y0 = np.floor(quad.min(0) - 2).astype(int)
        x1, y1 = np.ceil(quad.max(0) + 2).astype(int)
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(w, x1), min(h, y1)
        if x1 <= x0 or y1 <= y0:
            continue
        hi = tile.shape[0] - 0.5
        src = np.float32([[-0.5, -0.5], [hi, -0.5], [hi, hi], [-0.5, hi]])
        H = cv2.getPerspectiveTransform(src, (quad - [x0, y0]).astype("float32"))
        cv2.warpPerspective(
            tile,
            H,
            (x1 - x0, y1 - y0),
            image[y0:y1, x0:x1],
            borderMode=cv2.BORDER_TRANSPARENT,
        )
    noisy = cv2.GaussianBlur(image, (3, 3), 0.44).astype("int16") + rng.normal(
        0, 1.7, image.shape
    ).astype("int16")
    return cv2.imencode(
        ".jpg", np.clip(noisy, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 94]
    )[1].tobytes()


class Fixture:
    source = "fixture"

    def __init__(self, p, position, seed=None):
        self.profile = p
        self.position = position
        self.rng = np.random.default_rng(seed)

    def capture(self, issued):
        frames = []
        buffers = []
        for _ in range(2):
            started = time.monotonic_ns()
            data = raster(self.profile, self.position(), self.rng)
            frames.append(data)
            buffers.append(
                dict(
                    timestamp_ns=started,
                    finished_ns=time.monotonic_ns(),
                    jpeg_sha256=hashlib.sha256(data).hexdigest(),
                )
            )
        return frames, dict(backend="projected-jpeg-fixture", buffers=buffers)
