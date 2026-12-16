"""Measure lateral specimen motion during one camera-acknowledged wrist segment."""

from hashlib import sha256

import cv2
import numpy as np

RADIUS = 6
WINDOW = 1  # pixels on an axis that this segment does not command
MIN_SCORE = 0.90
SCORE_BAND = 0.025


def register(reference, image, knob):
    if reference.shape != (48, 48) or image.shape != reference.shape:
        raise ValueError("expected the enrolled 48 by 48 detector")
    if knob not in ("focus", "stage_x", "stage_y", "light"):
        raise ValueError("unknown microscope axis")
    template = reference[RADIUS:-RADIUS, RADIUS:-RADIUS].astype(np.float32)
    if np.ptp(template) == 0:
        return dict(state="unresolved", reason="flat reference")
    score = cv2.matchTemplate(image.astype(np.float32), template, cv2.TM_CCOEFF_NORMED)
    peak = float(score.max())
    y, x = np.where(score >= peak - SCORE_BAND)
    offsets = np.column_stack((x, y)) - RADIUS
    axes = [i for i, name in enumerate(("stage_x", "stage_y")) if knob != name]
    distances = np.abs(offsets[:, axes]).max(axis=1)
    state = "within window"
    if peak < MIN_SCORE or np.any(abs(offsets) == RADIUS):
        state = "unresolved"
    elif distances.min() > WINDOW:
        state = "displaced"
    elif distances.max() > WINDOW:
        state = "unresolved"
    best_y, best_x = np.unravel_index(score.argmax(), score.shape)
    return dict(
        state=state,
        peak=peak,
        best_xy_px=[int(best_x) - RADIUS, int(best_y) - RADIUS],
        credible_min_xy_px=offsets.min(axis=0).tolist(),
        credible_max_xy_px=offsets.max(axis=0).tolist(),
    )


def combined_state(states):
    if "displaced" in states:
        return "displaced"
    if "unresolved" in states:
        return "unresolved"
    return "within window"


def inspect_burst(folder, frames, knob):
    from joint_mount_chd_camera_steps import frame_index

    if len(frames) != 8:
        raise ValueError("expected eight moving exposures")
    samples = []
    first_epoch, first_seq = frame_index(frames[0])
    reference = previous = None
    for i, frame in enumerate(frames):
        epoch, sequence = frame_index(frame)
        if epoch != first_epoch or sequence != first_seq + i:
            raise ValueError("discontinuous optical displacement record")
        raw = (folder / "frames" / (frame["frame_id"] + ".png")).read_bytes()
        if sha256(raw).hexdigest() != frame["sha256"]:
            raise ValueError("field-motion pixel hash mismatch")
        image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if image is None or image.dtype != np.uint16 or image.shape != (48, 48):
            raise ValueError("invalid native microscope image")
        if reference is None:
            reference = image
            observation = dict(state="reference")
        else:
            anchor = register(reference, image, knob)
            adjacent = anchor if i == 1 else register(previous, image, knob)
            observation = dict(anchor, first_state=anchor["state"], adjacent=adjacent)
            observation["state"] = combined_state((anchor["state"], adjacent["state"]))
        previous = image
        samples.append(dict(frame=frame["frame_id"], **observation))
    state = combined_state({s["state"] for s in samples})
    return dict(knob=knob, state=state, samples=samples)
