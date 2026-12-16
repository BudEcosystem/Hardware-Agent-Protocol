"""Instantaneous flange motion in base coordinates for a configured TA90-A arm."""

import numpy as np
from kit import JOINT_MM, LIMIT_DEG


def differential(layout, pose, *, verify=False):
    frames, tip = layout.frames(pose)
    joints = np.asarray(
        [
            m
            for m, (kind, _) in zip(frames, layout.modules, strict=True)
            if kind == "joint"
        ]
    )
    axes = joints[:, :3, 2].T
    jv = np.cross(axes.T, tip[:3, 3] - joints[:, :3, 3]).T
    # Normalize length for the singular-value comparison. Keep the dimensional map for use.
    singular = np.linalg.svd(np.vstack([jv / JOINT_MM, axes]), compute_uv=False)
    threshold = 1e-8 * singular[0]
    result = dict(
        linear_mm_per_rad=jv.tolist(),
        angular_rad_per_rad=axes.tolist(),
        length_scale_mm=JOINT_MM,
        singular_values=singular.tolist(),
        relative_rank_tolerance=1e-8,
        instantaneous_rank=int(np.sum(singular > threshold)),
    )
    if verify:
        err_v = err_w = 0.0
        q = np.array(pose, dtype=float)
        for i in range(len(q)):
            hi = q.copy()
            lo = q.copy()
            hi[i] = min(q[i] + 0.0001, LIMIT_DEG)
            lo[i] = max(q[i] - 0.0001, -LIMIT_DEG)
            b = layout.frames(lo)[1]
            a = layout.frames(hi)[1]
            delta = np.deg2rad(hi[i] - lo[i])
            spin = a[:3, :3] @ b[:3, :3].T
            skew = (spin - spin.T) / (2 * delta)
            w = np.array([skew[2, 1], skew[0, 2], skew[1, 0]])
            err_v = max(err_v, np.linalg.norm((a[:3, 3] - b[:3, 3]) / delta - jv[:, i]))
            err_w = max(err_w, np.linalg.norm(w - axes[:, i]))
        if err_v > 0.005 or err_w > 1e-7:
            raise ValueError(
                f"Flange differential disagrees with forward kinematics: {err_v}, {err_w}"
            )
        result.update(
            max_finite_difference_linear_mm_per_rad=float(err_v),
            max_finite_difference_angular=float(err_w),
        )
    return result
