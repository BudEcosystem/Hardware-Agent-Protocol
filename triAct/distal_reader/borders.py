"""Locate the physical outer border of a black tag on a white quiet zone."""

import cv2
import numpy as np


def refine(gray, quad, intrinsics, distortion):
    """Return four undistorted pixel corners in the input ArUco winding/order.

    Each border comes from the half-contrast position of intensity profiles
    sampled in the ORIGINAL distorted pixels. Fit straight borders only after
    correcting local lens distortion. Refuse absent contrast or a ragged edge.
    """
    normals, intercepts = [], []
    fractions = np.linspace(0.12, 0.88, 42)
    offsets = np.linspace(-4, 4, 65)
    for start, end in zip(quad, np.roll(quad, -1, axis=0)):
        tangent = end - start
        inward = np.array([-tangent[1], tangent[0]]) / np.linalg.norm(tangent)
        centres = start + fractions[:, None] * tangent
        pixels = (centres[:, None, :] + offsets[None, :, None] * inward).astype(
            np.float32
        )
        intensity = cv2.remap(
            gray, pixels[..., 0], pixels[..., 1], cv2.INTER_LINEAR
        ).astype(float)
        white = np.median(intensity[:, :8], axis=1)
        black = np.median(intensity[:, -8:], axis=1)
        half = (white + black) / 2
        below = intensity < half[:, None]
        at = below.argmax(axis=1)
        # Reject clipped search windows and multiple threshold transitions.
        good = (
            (white - black > 42)
            & (at > 0)
            & (at < len(offsets) - 1)
            & (np.sum(below[:, 1:] != below[:, :-1], axis=1) == 1)
        )
        rows = np.flatnonzero(good)
        if len(rows) < 30:
            raise ValueError(
                "Too few high-contrast crossings on the distal mark border."
            )
        right = at[rows]
        y0, y1 = intensity[rows, right - 1], intensity[rows, right]
        distance = offsets[right - 1] + (half[rows] - y0) / (y1 - y0) * (
            offsets[1] - offsets[0]
        )
        raw = centres[rows] + distance[:, None] * inward
        pts = cv2.undistortPoints(
            raw.reshape(-1, 1, 2), intrinsics, distortion, P=intrinsics
        ).reshape(-1, 2)
        vx, vy, x, y = (
            cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.001, 0.001).flatten().astype(float)
        )
        normal = np.array([-vy, vx])
        residual = np.abs((pts - [x, y]) @ normal)
        if np.percentile(residual, 90) > 0.35:
            raise ValueError("Distal mark border is irregular or obscured.")
        normals.append(normal)
        intercepts.append(normal @ [x, y])
    normals, intercepts = np.array(normals), np.array(intercepts)
    corners = []
    for j in range(4):
        indices = [j - 1, j]
        edges = normals[indices]
        if abs(np.linalg.det(edges)) < 0.15:
            raise ValueError("Distal mark borders give no well-conditioned corner.")
        corners.append(np.linalg.solve(edges, intercepts[indices]))
    return np.array(corners)
