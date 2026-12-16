"""Independent pinhole/optics fixture for the two distal UVC cameras.

The sole plant input is the actual downstream selector translation or lever angle.
The sensor interface returns JPEGs and local clock information only. The CAD
coordinates and synthetic lens recipe below are independent of the measuring
algorithm and its fitted homography.
"""

import math
from pathlib import Path
import time

import cv2
import numpy as np

from .acquisition import calibration, settings_hash
from .commission import qualify, record

HEIGHT, WIDTH = 2448, 3264
SIDE_MM = 4.0
DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
DISTORTION = (-0.084, 0.026, 0.00055, -0.00032, -0.001)
FOCAL_PX = WIDTH / (2 * math.tan(math.radians(65 / 2)))
K = np.array([[FOCAL_PX, 0, 1628.7], [0, FOCAL_PX, 1221.2], [0, 0, 1]])
# Tag coordinates are (world X,world Y) for iris and (world X,-world Z)
# for beam. Columns and rows increase along those two axes at neutral.
STATIONS = {
    "iris_pct": {
        "lens": (21.0, -90.0, 70.0),
        "look": (24.0, -51.0, 113.4),
        "board": (1.0, 0.0, 0.0),
        "fixed": {10: (13.0, -57.0), 11: (36.0, -57.0), 13: (41.0, -41.0)},
        "moving": 12,
        "neutral": (23.0, -46.0),
        "origin": (0.0, -32.0),
        "travel": [-12.20913, 12.88533],
        "domain": [-13.3, 13.9],
        "checks": [-12.20913, -8.25, -3.1, 0.0, 4.6, 9.3, 12.88533],
    },
    "beam_path": {
        "lens": (65.0, -91.0, 265.0),
        "look": (43.0, -33.0, 270.0),
        "board": (0.0, 0.0, 1.0),
        "fixed": {20: (36.0, -277.0), 21: (55.0, -277.0), 23: (55.0, -258.0)},
        "moving": 22,
        "neutral": (35.0, -264.0),
        "origin": (35.0, -264.0),
        "travel": [0.0, 5.9570503],
        "domain": [-0.22, 6.18],
        "checks": [0.0, 0.19, 1.32, 2.85, 4.65, 5.75, 5.9570503],
    },
}
REVIEW = (
    Path(__file__).resolve().parents[1]
    / "design"
    / "distal-reader"
    / "review"
    / "vision"
)


def square(centre):
    return np.array(centre) + SIDE_MM / 2 * np.array(
        [[-1.0, -1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]]
    )


def make_profile():
    """Unqualified camera-pair profile. No hardware identity or measured bounds."""
    controls = {}
    for name, s in STATIONS.items():
        iris = name == "iris_pct"
        axis = np.subtract(s["neutral"], s["origin"]) if iris else np.array([1.0, 0.0])
        radius = np.linalg.norm(axis)
        c = dict(
            mount_id="CAD-AX07-tag12" if iris else "CAD-AX08-tag22",
            intrinsics=K.tolist(),
            distortion=list(DISTORTION),
            shape=[HEIGHT, WIDTH],
            roi_xywh=[790, 630, 1800, 1390],
            projection_model="calibrated",
            border_model="half-height",
            fixed_tags_mm={str(i): square(p).tolist() for i, p in s["fixed"].items()},
            moving_tag=s["moving"],
            origin_mm=list(s["origin"]),
            zero_direction=(axis / radius).tolist(),
            radius_mm=float(radius),
            marker_side_mm=SIDE_MM,
            minimum_side_px=86.0,
            reference_limit_mm=0.030,
            side_limit_mm=0.048,
            path_limit_mm=0.057,
            position_domain=s["domain"].copy(),
            usable_domain=s["travel"].copy(),
            check_positions=s["checks"].copy(),
            check_position_tolerance=0.001,
            burst_limit=0.05 if iris else 0.012,
            maximum_usable_error=0.05 if iris else 0.014,
            additional_error=0.005 if iris else 0.00065,
        )
        controls[name] = c
    return {
        "format": "triact.distal-reader/1",
        "reader_uid": "synthetic-UB0240-pair-v1",
        "source": "fixture",
        "controls": controls,
    }


def transform(station, rng):
    """Translate and rotate world points into a slightly varying camera frame."""
    lens = np.array(station["lens"]) + rng.uniform(-0.13, 0.13, 3)
    aim = np.array(station["look"]) + rng.uniform(-0.18, 0.18, 3)
    forward = aim - lens
    forward /= np.linalg.norm(forward)
    board = np.asarray(station["board"])
    horizontal = board - forward * np.dot(board, forward)
    horizontal /= np.linalg.norm(horizontal)
    vertical = np.cross(forward, horizontal)
    roll = rng.uniform(-0.009, 0.009)
    cs, sn = math.cos(roll), math.sin(roll)
    rot = np.array(
        [horizontal * cs + vertical * sn, -horizontal * sn + vertical * cs, forward]
    )
    return cv2.Rodrigues(rot)[0], -rot @ lens


def project_world(control, xy, depth, extrinsics, distortion):
    if control == "iris_pct":
        xyz = np.column_stack((xy, np.full(len(xy), 113.4 + depth)))
    else:
        xyz = np.column_stack((xy[:, 0], np.full(len(xy), -33.0 + depth), -xy[:, 1]))
    return cv2.projectPoints(xyz, *extrinsics, K, distortion)[0][:, 0, :]


def grid(control, i, pose, defect):
    s = STATIONS[control]
    moving = i == s["moving"]
    # The artwork has a 0.8 mm quiet zone around six black/data cells.
    axis = np.arange(-1.0, 8.0) * SIDE_MM / 6 - SIDE_MM / 2
    axis[[0, -1]] = [-SIDE_MM / 2 - 0.8, SIDE_MM / 2 + 0.8]
    xy = np.stack(np.meshgrid(axis, axis), -1).reshape(-1, 2)
    if moving and defect == "deformed":
        xy[:, 0] *= 1.14
    xy += s["neutral"] if moving else s["fixed"][i]
    if moving:
        if control == "beam_path":
            xy[:, 0] += pose
        else:
            a = math.radians(pose)
            rotation = np.array(
                [[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]
            )
            xy = (xy - s["origin"]) @ rotation.T + s["origin"]
    return xy


def paint(
    frame, control, i, pose, camera, dist, levels, rng, defect, height, moving_depth
):
    s = STATIONS[control]
    moving = i == s["moving"]
    if moving and defect == "occluded":
        return
    depth = (height if control == "iris_pct" else 0.0) + (
        (1.6 if defect == "parallax" else moving_depth) if moving else 0.0
    )
    p = project_world(
        control, grid(control, i, pose, defect), depth, camera, dist
    ).reshape(9, 9, 2)
    lo = np.floor(p.min(axis=(0, 1))).astype(int) - 3
    hi = np.ceil(p.max(axis=(0, 1))).astype(int) + 4
    x, y = lo
    w, h = hi - lo
    if x < 0 or y < 0 or x + w > WIDTH or y + h > HEIGHT:
        raise ValueError("Rendered mark extends outside this fixture camera.")
    # Inverse-project every native pixel through the distorted lens to the
    # moving plane. This preserves curved projected marker borders. Pixels
    # intersecting a printed cell boundary are area sampled on an 8x8 grid.
    basis = grid(control, i, pose, defect).reshape(9, 9, 2)
    plane_origin = basis[1, 1]
    axis_u, axis_v = basis[1, 2] - plane_origin, basis[2, 1] - plane_origin
    if control == "iris_pct":
        origin = np.r_[plane_origin, 113.4 + depth]
        u, v = np.r_[axis_u, 0.0], np.r_[axis_v, 0.0]
    else:
        origin = np.array([plane_origin[0], -33.0 + depth, -plane_origin[1]])
        u, v = (np.array([a[0], 0.0, -a[1]]) for a in (axis_u, axis_v))
    rotation, _ = cv2.Rodrigues(camera[0])
    axes = np.column_stack((rotation @ u, rotation @ v, rotation @ origin + camera[1]))
    ys, xs = np.mgrid[y : y + h, x : x + w]
    pix = np.stack((xs, ys), -1).astype(np.float64)
    rays = cv2.undistortPoints(pix.reshape(-1, 1, 2), K, dist).reshape(h, w, 2)
    cell = cv2.perspectiveTransform(rays, np.linalg.inv(axes))
    value_x = np.gradient(cell, axis=1)
    value_y = np.gradient(cell, axis=0)
    bitmap = cv2.aruco.generateImageMarker(
        DICT, 44 if defect == "swapped" and moving else i, 6
    )
    white, black = levels
    ink = np.where(bitmap, white, black)

    def sample(coords, background):
        indices = np.floor(coords).astype(np.int32)
        printed = np.all((indices >= 0) & (indices < 6), axis=-1)
        quiet = np.all((coords >= -1.2) & (coords < 7.2), axis=-1)
        u_idx, v_idx = np.moveaxis(np.clip(indices, 0, 5), -1, 0)
        return np.where(printed, ink[v_idx, u_idx], np.where(quiet, white, background))

    background = frame[y : y + h, x : x + w]
    patch = sample(cell, background)
    radius = 0.51 * (abs(value_x) + abs(value_y))
    edge_distance = np.minimum(
        abs(cell - np.rint(cell)), np.minimum(abs(cell + 1.2), abs(cell - 7.2))
    )
    edges = np.any(edge_distance <= radius, axis=-1) & np.all(
        (cell > -1.3) & (cell < 7.3), axis=-1
    )
    offsets = (np.arange(8) + 0.5) / 8 - 0.5
    dx, dy = np.meshgrid(offsets, offsets)
    subcells = (
        cell[edges, None]
        + dx.reshape(1, -1, 1) * value_x[edges, None]
        + dy.reshape(1, -1, 1) * value_y[edges, None]
    )
    sample_values = sample(subcells, background[edges, None])
    patch[edges] = np.rint(sample_values.mean(axis=1))
    patch = cv2.GaussianBlur(patch.astype(np.uint8), (5, 5), rng.uniform(0.60, 0.92))
    noise = rng.normal(0.0, rng.uniform(0.7, 2.0), patch.shape).astype(np.int16)
    frame[y : y + h, x : x + w] = np.clip(
        patch.astype(np.int16) + noise, 0, 255
    ).astype(np.uint8)


class Fixture:
    source = "fixture"

    def __init__(self, profile, pose_provider, *, seed=None):
        if profile.get("source") != "fixture":
            raise ValueError("Synthetic frames require a fixture profile.")
        self.read_pose = pose_provider
        self.rng = np.random.default_rng(seed)
        self.sequence = 0
        self.defect = None
        self.condenser_height_mm = 0.0
        self.moving_depth_mm = 0.0

    def capture(self, control, issued):
        if issued > time.monotonic_ns():
            raise ValueError("Future capture request.")
        station = STATIONS[control]
        originals, buffers = [], []
        started = time.monotonic_ns()
        for n in range(2):
            pose = float(self.read_pose(control))
            if self.defect == "motion" and n:
                pose += 0.30
            camera = transform(station, self.rng)
            dist = np.array(DISTORTION)
            # Small independent lens-fit residual in the render only.
            dist[0] += self.rng.uniform(-0.00012, 0.00012)
            height_grid = self.rng.uniform(68.0, 108.0, (12, 16)).astype(np.uint8)
            frame = cv2.resize(
                height_grid, (WIDTH, HEIGHT), interpolation=cv2.INTER_CUBIC
            )
            intensity = self.rng.uniform(0.82, 1.05)
            levels = (round(221 * intensity), round(32 * intensity))
            for tag_id in (*station["fixed"], station["moving"]):
                paint(
                    frame,
                    control,
                    tag_id,
                    pose,
                    camera,
                    dist,
                    levels,
                    self.rng,
                    self.defect,
                    self.condenser_height_mm,
                    self.moving_depth_mm,
                )
            quality = int(self.rng.integers(80, 94))
            color = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            ok, jpeg = cv2.imencode(
                ".jpg",
                color,
                [
                    cv2.IMWRITE_JPEG_QUALITY,
                    quality,
                    cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
                    cv2.IMWRITE_JPEG_SAMPLING_FACTOR_422,
                ],
            )
            if not ok:
                raise OSError("Fixture JPEG encoder failed.")
            originals.append(jpeg.tobytes())
            self.sequence += 1
            buffers.append(
                dict(sequence=self.sequence, timestamp_ns=time.monotonic_ns())
            )
        return originals, dict(
            connection="fixture-" + control, stream_start_ns=started, buffers=buffers
        )


def generate_registration(directory, *, seed=706241, profile=None):
    """Capture independent gauge-point records then exercise the production qualifier."""
    out = Path(directory)
    profile = make_profile() if profile is None else profile
    pose = {}
    source = Fixture(profile, pose.__getitem__, seed=seed)
    for control, settings in profile["controls"].items():
        ref_error = 0.001 if control == "iris_pct" else 0.00040
        for direction in (1, -1):
            for k, x in enumerate(settings["check_positions"][::direction]):
                source.condenser_height_mm = (k % 3 - 1) * 2.0 * direction
                pose[control] = x
                record(
                    profile,
                    source,
                    control,
                    out / "records" / f"{control}-{direction:+d}-{k}",
                    x,
                    ref_error,
                    direction,
                    "synthetic-independent-pose-" + control,
                )
    qualify(profile, out / "records", out / "qualified")
    return out / "qualified" / "registration.json"


def fixture_registration(directory=None):
    """Load the shipped fixture receipt or generate/reuse a local immutable copy."""
    name = (
        REVIEW / "qualified" / "registration.json"
        if directory is None
        else Path(directory) / "qualified" / "registration.json"
    )
    if not name.is_file() and directory is not None:
        name = generate_registration(directory)
    profile, checksum = calibration(name, source="fixture")
    if settings_hash(profile["controls"]) != settings_hash(make_profile()["controls"]):
        raise ValueError(
            "Stored fixture calibration registers a different optical layout."
        )
    return profile, checksum
