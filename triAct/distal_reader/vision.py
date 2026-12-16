"""Measure a translating or rotating factory control against local coplanar fiducials."""

import math

import cv2
import numpy as np

from .borders import refine

DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)


def points(value, shape):
    a = np.asarray(value, dtype=np.float64)
    if a.shape != shape or not np.isfinite(a).all():
        raise ValueError("Invalid distal optical calibration geometry.")
    return a


def project(coords, matrix):
    return cv2.perspectiveTransform(
        np.asarray(coords, np.float64).reshape(1, -1, 2), matrix
    )[0]


def plane_from_camera(world, image, intrinsics, *, with_centre=False):
    """Fit a rigid plane with known camera intrinsics. Image corners are undistorted."""
    centre = world.mean(axis=0)
    xyz = np.column_stack((world - centre, np.zeros(len(world))))
    ok, rvecs, tvecs, _ = cv2.solvePnPGeneric(
        xyz, image, intrinsics, None, flags=cv2.SOLVEPNP_IPPE
    )
    if not ok:
        raise ValueError("The fixed targets do not establish a camera pose.")
    candidates = []
    shift = np.eye(3)
    shift[:2, 2] = centre
    for rvec, tvec in zip(rvecs, tvecs):
        rvec, tvec = cv2.solvePnPRefineLM(xyz, image, intrinsics, None, rvec, tvec)
        rotation, _ = cv2.Rodrigues(rvec)
        if ((xyz @ rotation[2]) + tvec[2]).min() <= 0:
            continue
        camera = intrinsics @ np.column_stack((rotation[:, :2], tvec))
        pose = shift @ np.linalg.inv(camera)
        residual = np.linalg.norm(project(image, pose) - world, axis=1).max()
        camera_centre = (-rotation.T @ tvec).ravel()
        camera_centre[:2] += centre
        candidates.append((residual, pose, camera_centre))
    if not candidates:
        raise ValueError("The registered marks have no front-facing solution.")
    _, pose, camera_centre = min(candidates, key=lambda entry: entry[0])
    return (pose, camera_centre) if with_centre else pose


def mounting_error(control, quad, camera, origin, axis, bounds):
    """Enclose motion along each camera ray for four possibly non-coplanar tag corners."""
    h, slip, centre_error = (
        bounds[k]
        for k in ("normal_relief_mm", "in_plane_shift_mm", "camera_centre_error_mm")
    )
    depth = abs(camera[2]) - centre_error
    if depth <= h:
        raise ValueError("The fitted camera does not resolve this target plane.")
    rays = camera[:2] - quad

    def along(direction):
        return float(
            (np.abs(rays @ direction).mean() + centre_error) * h / depth + slip
        )

    if control == "beam_path":
        return along(axis)
    delta = quad.mean(axis=0) - origin
    radius = np.linalg.norm(delta)
    if radius <= 0:
        raise ValueError("The observed iris flag is at the rotation axis.")
    radial = delta / radius
    inside = radius - along(radial)
    if inside <= 0:
        raise ValueError("The target mount cannot resolve an iris angle.")
    tangent = np.array([-radial[1], radial[0]])
    return math.degrees(math.atan2(along(tangent), inside))


class Target:
    def __init__(self, control, cfg):
        self.control, self.cfg = control, cfg
        if cfg.get("border_model", "half-height") not in (
            "opencv",
            "half-height",
        ) or cfg.get("projection_model", "calibrated") not in (
            "projective",
            "calibrated",
        ):
            raise ValueError("Unknown distal optical measurement model.")
        self.intrinsics = points(cfg["intrinsics"], (3, 3))
        self.mount_bounds = cfg.get(
            "mount_bounds",
            {
                "normal_relief_mm": 0.0,
                "in_plane_shift_mm": 0.0,
                "camera_centre_error_mm": 0.0,
            },
        )
        if any(
            not math.isfinite(self.mount_bounds[k]) or self.mount_bounds[k] < 0
            for k in ("normal_relief_mm", "in_plane_shift_mm", "camera_centre_error_mm")
        ):
            raise ValueError("Invalid target mounting bounds.")
        self.distortion = points(cfg["distortion"], (5,))
        if min(self.intrinsics[0, 0], self.intrinsics[1, 1]) <= 0 or not np.array_equal(
            self.intrinsics[2], [0, 0, 1]
        ):
            raise ValueError("Invalid camera intrinsics.")
        self.fixed = {
            int(k): points(v, (4, 2)) for k, v in cfg["fixed_tags_mm"].items()
        }
        self.moving = cfg["moving_tag"]
        self.ids = {*self.fixed, self.moving}
        if (
            len(self.fixed) < 2
            or self.moving in self.fixed
            or any(type(i) is not int or not 0 <= i < 50 for i in self.ids)
        ):
            raise ValueError(
                "Register distinct stationary and moving marker identities."
            )
        self.land = np.concatenate(list(self.fixed.values()))
        self.origin = points(cfg["origin_mm"], (2,))
        self.axis = points(cfg["zero_direction"], (2,))
        if abs(np.linalg.norm(self.axis) - 1) > 1e-6:
            raise ValueError("Register a unit reference direction in the target plane.")
        for name in (
            "marker_side_mm",
            "minimum_side_px",
            "reference_limit_mm",
            "side_limit_mm",
            "path_limit_mm",
            "qualified_error",
            "burst_limit",
        ):
            if not math.isfinite(cfg[name]) or cfg[name] <= 0:
                raise ValueError("Invalid camera qualification " + name)
        if control == "iris_pct" and not 0 < cfg["radius_mm"] < math.inf:
            raise ValueError("Invalid lever radius.")
        self.domain = points(cfg["position_domain"], (2,))
        if self.domain[0] >= self.domain[1]:
            raise ValueError("Register an ordered interval covering certified poses.")
        self.shape = tuple(cfg["shape"])
        if len(self.shape) != 2 or any(
            type(n) is not int or n < 100 for n in self.shape
        ):
            raise ValueError("Register the camera mode in native pixels.")
        roi = cfg["roi_xywh"]
        if (
            len(roi) != 4
            or any(type(n) is not int for n in roi)
            or min(roi[:2]) < 0
            or min(roi[2:]) < 64
            or roi[0] + roi[2] > self.shape[1]
            or roi[1] + roi[3] > self.shape[0]
        ):
            raise ValueError(
                "Registered measurement crop is outside the captured frame."
            )
        params = cv2.aruco.DetectorParameters()
        params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        params.errorCorrectionRate = 0
        self.detector = cv2.aruco.ArucoDetector(DICTIONARY, params)

    def measure_pixels(self, gray):
        if gray.dtype != np.uint8 or gray.shape != self.shape:
            raise ValueError("Distal image size or format has changed.")
        x, y, w, h = self.cfg["roi_xywh"]
        corners, ids, _ = self.detector.detectMarkers(gray[y : y + h, x : x + w])
        if ids is None or len(ids) != len(self.ids) or set(ids.flatten()) != self.ids:
            raise ValueError("Missing, duplicated or unidentified distal marker.")
        seen = {}
        for label, quad in zip(ids.flatten(), corners):
            raw = quad.reshape(4, 2) + np.array([x, y])
            if (
                np.linalg.norm(raw - np.roll(raw, 1, axis=0), axis=1).min()
                < self.cfg["minimum_side_px"]
            ):
                raise ValueError("Target marker is smaller than its qualified image.")
            if self.cfg.get("border_model", "half-height") == "half-height":
                seen[int(label)] = refine(gray, raw, self.intrinsics, self.distortion)
            else:
                seen[int(label)] = cv2.undistortPoints(
                    raw.reshape(4, 1, 2),
                    self.intrinsics,
                    self.distortion,
                    P=self.intrinsics,
                ).reshape(4, 2)
        image_landmarks = np.concatenate([seen[k] for k in self.fixed])
        if self.cfg.get("projection_model", "calibrated") == "projective":
            plane, _ = cv2.findHomography(image_landmarks, self.land, method=0)
            if any(self.mount_bounds.values()):
                raise ValueError(
                    "Mount error bounds require a calibrated rigid camera pose."
                )
            camera = None
        else:
            plane, camera = plane_from_camera(
                self.land, image_landmarks, self.intrinsics, with_centre=True
            )
        if plane is None or not np.isfinite(plane).all():
            raise ValueError("Stationary marks give no registered projection.")
        error = np.linalg.norm(
            project(image_landmarks, plane) - self.land, axis=1
        ).max()
        if error > self.cfg["reference_limit_mm"]:
            raise ValueError("Stationary reference residual exceeds qualification.")
        quad = project(seen[self.moving], plane)
        side = self.cfg["marker_side_mm"]
        lens = np.linalg.norm(quad - np.roll(quad, 1, axis=0), axis=1)
        diagonals = np.linalg.norm(quad[:2] - quad[2:], axis=1)
        shape_error = max(
            np.abs(lens - side).max(), np.abs(diagonals / math.sqrt(2) - side).max()
        )
        if shape_error > self.cfg["side_limit_mm"]:
            raise ValueError(
                "Moving mark has left its registered plane or changed shape."
            )
        centre = quad.mean(axis=0)
        delta = centre - self.origin
        along = float(delta @ self.axis)
        across = float(-delta[0] * self.axis[1] + delta[1] * self.axis[0])
        if self.control == "beam_path":
            position, path_error = along, abs(across)
        else:
            position = math.degrees(math.atan2(across, along))
            path_error = abs(np.linalg.norm(delta) - self.cfg["radius_mm"])
        if (
            path_error > self.cfg["path_limit_mm"]
            or not self.domain[0] <= position <= self.domain[1]
        ):
            raise ValueError("Distal mark lies outside the registered locus.")
        bound = (
            mounting_error(
                self.control, quad, camera, self.origin, self.axis, self.mount_bounds
            )
            if camera is not None
            else 0.0
        )
        return {
            "position": position,
            "mounting_uncertainty": bound,
            "reference_residual_mm": float(error),
            "shape_residual_mm": float(shape_error),
            "locus_residual_mm": float(path_error),
            "moving_centre_mm": centre.tolist(),
        }

    def burst(self, originals):
        if len(originals) != 2:
            raise ValueError("Two independently acquired distal frames are required.")
        rows = []
        for data in originals:
            gray = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
            if gray is None:
                raise ValueError("Distal camera returned an undecodable frame.")
            rows.append(self.measure_pixels(gray))
        first, second = [row["position"] for row in rows]
        spread = abs(first - second)
        if spread > self.cfg["burst_limit"]:
            raise ValueError(
                "Factory control moved or image estimates diverged during the burst."
            )
        # The registered single-frame error includes spatial bias, metrology,
        # optics and parallax. Enclose both readings, including their spread.
        return (
            (first + second) / 2,
            self.cfg["qualified_error"]
            + max(r["mounting_uncertainty"] for r in rows)
            + spread / 2,
            rows,
        )
