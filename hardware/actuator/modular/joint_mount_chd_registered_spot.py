"""Reidentify a previously isolated bead after a measured lateral stage move."""

import argparse
import asyncio
from functools import partial
from hashlib import sha256
from io import BytesIO
import math

import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates

from bead_volume import SCALE
from joint_mount_chd_axis_readout import fit_axes, read_axis
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_native_spot import refine
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import ImageInspection
from rack_bead_focus import Inconclusive


def window(raw, previous_raw, previous_xy, old_pose, pose, *, calibrated_gain=False):
    if any(
        not math.isfinite(q[k])
        for q in (old_pose, pose)
        for k in ("stage_x", "stage_y", "focus", "light")
    ):
        raise Inconclusive("invalid tracking readback")
    if any(
        abs(old_pose[k] - pose[k]) > 0.1
        for k in (("focus",) if calibrated_gain else ("focus", "light"))
    ):
        raise Inconclusive("tracking focus or gain changed")
    shift = np.array(
        [
            SCALE[i] * (pose[k] - old_pose[k])
            for i, k in enumerate(("stage_x", "stage_y"))
        ]
    )
    predicted = np.asarray(previous_xy) - shift
    if not np.isfinite(predicted).all() or min(*predicted, *(47 - predicted)) < 8:
        raise Inconclusive("tracking window reaches camera edge")
    pixels = decoded(raw)
    yy, xx = np.indices(pixels.shape)
    keep = (xx - predicted[0]) ** 2 + (yy - predicted[1]) ** 2 <= 8**2
    masked = np.where(keep, pixels, np.median(pixels)).astype(np.uint16)
    buf = BytesIO()
    Image.fromarray(masked).save(buf, format="PNG")
    region = buf.getvalue()
    if np.any(pixels[keep] >= 4090):
        raise Inconclusive("tracked window is saturated")
    fitted, _ = refine(region, dict(status="located", x=predicted[0], y=predicted[1]))
    if fitted["status"] != "located":
        raise Inconclusive("registered window contains no resolved spot")
    xy = np.array([fitted["x"], fitted["y"]])
    residual = float(np.linalg.norm(xy - predicted))
    if residual > 1.0:
        raise Inconclusive("peak missed predicted stage displacement")
    dy, dx = np.mgrid[-5:6, -5:6]

    def patch(img, center):
        return map_coordinates(img, [dy + center[1], dx + center[0]], order=1).ravel()

    old = patch(decoded(previous_raw), previous_xy)
    new = patch(pixels, xy)
    if min(np.std(old), np.std(new)) < 2:
        raise Inconclusive("tracked patch lacks contrast")
    ratio = float((np.max(new) - np.median(new)) / (np.max(old) - np.median(old)))
    if calibrated_gain:
        ratio /= 2 ** ((pose["light"] - old_pose["light"]) / 50)
    corr = float(np.corrcoef(old, new)[0, 1])
    if corr < 0.94 or not 0.7 <= ratio <= 1.4:
        raise Inconclusive("local feature appearance changed")
    return region, dict(
        predicted_xy=predicted.tolist(),
        measured_xy=xy.tolist(),
        residual_px=residual,
        patch_correlation=corr,
        contrast_ratio=ratio,
        window_sha256=sha256(region).hexdigest(),
    )


class RegisteredSpot(ImageInspection):
    calibrated_gain = False
    fallback_reasons = {"weak or ambiguous peak"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.anchor = None

    async def locate(self, model, trace):
        pose = dict(self.dials)
        frame = self.last
        raw = (self.folder / "frames" / (frame["frame_id"] + ".png")).read_bytes()
        if sha256(raw).hexdigest() != frame["sha256"]:
            raise Inconclusive("tracking exposure differs from frame receipt")
        try:
            xy = await super().locate(model, trace)
        except Inconclusive:
            if (
                not self.anchor
                or not trace
                or trace[-1].get("frame_id") != frame["frame_id"]
                or trace[-1].get("native_spot_fit", {}).get("reason")
                not in self.fallback_reasons
            ):
                raise
            anchor, old_raw = self.anchor
            region, evidence = window(
                raw,
                old_raw,
                anchor["xy"],
                anchor["dials"],
                pose,
                calibrated_gain=self.calibrated_gain,
            )
            axes = []
            for i in range(2):
                await self.verify_pose("registered image reading")
                row = await read_axis(model, region, i)
                axes.append(row)
                trace.append(
                    dict(
                        **row,
                        tracking_anchor=anchor,
                        tracking_fit=evidence,
                        calibrated_gain=self.calibrated_gain,
                        frame_id=frame["frame_id"],
                        source_sha256=frame["sha256"]
                    )
                )
            await self.verify_pose("registered image reading")
            _, (fitted, detail) = fit_axes(region, axes)
            trace[-1].update(confirmed_measurement=fitted, confirmed_fit=detail)
            if fitted["status"] != "located":
                raise Inconclusive("model did not confirm the registered spot")
            xy = [fitted["x"], fitted["y"]]
        if self.anchor:
            anchor = self.anchor[0]
            expected = np.array(anchor["xy"]) - [
                SCALE[i] * (pose[k] - anchor["dials"][k])
                for i, k in enumerate(("stage_x", "stage_y"))
            ]
            # After refocusing an optical feature can move across a light-sheet image.
            # Require a close match before assigning a new reference.
            if math.dist(xy, expected) > 2.5:
                raise Inconclusive("new optical observation lost the tracked bead")
        self.anchor = (dict(frame_id=frame["frame_id"], xy=xy, dials=pose), raw)
        return xy


async def run(field, name):
    folder, profile = await selected_inspection(
        field, name, lambda _: partial(RegisteredSpot, confirm_axes=True)
    )
    write_json(folder / "tracking-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("field", choices=["zeiss-fs000", "zeiss-fs100"])
    cli.add_argument("name")
    a = cli.parse_args()
    if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
        cli.error("invalid episode name")
    asyncio.run(run(a.field, a.name))
