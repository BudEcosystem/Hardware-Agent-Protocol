"""Check the residual optical shift after compensating for measured microscope stage travel."""

import cv2
import numpy as np

from joint_mount_chd_field_motion import register, RADIUS


def residual(reference, image, displacement, *, spatial_confirmation=False):
    """displacement is the expected (x, y) image motion in detector pixels."""
    delta = np.asarray(displacement, dtype=float)
    if delta.shape != (2,) or not np.isfinite(delta).all():
        raise ValueError("invalid image displacement")
    if reference.shape != (48, 48) or image.shape != reference.shape:
        raise ValueError("expected the enrolled detector geometry")
    if np.max(np.abs(delta)) > RADIUS - 1:
        return "unresolved"
    if np.any(delta):
        center = tuple(float(23.5 + x) for x in delta)
        image = cv2.getRectSubPix(image.astype(np.float32), (48, 48), center)
    result = register(reference, image, "focus")
    if "credible_min_xy_px" in result:
        # A correlation near the edge may have sampled extrapolated image pixels.
        # Only use placements for which the entire comparison patch is supported.
        low = delta + np.array(result["credible_min_xy_px"])
        high = delta + np.array(result["credible_max_xy_px"])
        if np.any(low < -RADIUS) or np.any(high > RADIUS):
            return "unresolved"
    if spatial_confirmation and result["state"] == "unresolved" and "peak" in result:
        # Only reconsider a weak peak when every credible RAW placement is
        # already inside the one-pixel tolerance. Preserve spatial ambiguity.
        low = np.asarray(result["credible_min_xy_px"])
        high = np.asarray(result["credible_max_xy_px"])
        if np.all(low >= -1) and np.all(high <= 1):

            def smooth(pixels):
                return cv2.GaussianBlur(pixels.astype(np.float32), (5, 5), 0.55)

            confirmation = register(smooth(reference), smooth(image), "focus")
            if confirmation["state"] == "within window":
                return "within window"
    return result["state"]
