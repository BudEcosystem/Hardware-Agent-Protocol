"""Choose a seated pickup pose among adjacent load-encoder joint coordinates."""

from contextvars import ContextVar
from itertools import product

import numpy as np

from pickup_dimensions import LENGTH

ENABLED = ContextVar("encoder_registered_pickup_seats", default=False)
COUNT_DEG = 360 / 65536


def register_seat(layout, target):
    """Minimize displacement at both ends of the seated tool, preserving wrist roll."""
    q = np.asarray(target, dtype=float)
    nominal = layout.frames(q)[1]

    def ends(frame):
        face = frame[:3, 3]
        return np.array([face, face + LENGTH * frame[:3, 2]])

    reference = ends(nominal)
    counts = q[:3] / COUNT_DEG
    choices = [np.unique([np.floor(c), np.ceil(c)]) for c in counts]
    candidates = []
    for code in product(*choices):
        pose = [*(np.asarray(code) * COUNT_DEG), q[-1]]
        delta = ends(layout.frames(pose)[1]) - reference
        candidates.append((max(np.linalg.norm(delta, axis=1)), pose))
    error, result = min(candidates)
    if error >= 0.05:
        raise ValueError("no neighboring encoder pose within the pickup seat tolerance")
    return result
