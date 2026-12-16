"""Use a reversible stage probe to view a clipped microscope feature at fixed focus."""

import argparse
import asyncio
from functools import partial
from hashlib import sha256
from io import BytesIO
import json
import math

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates, maximum_filter

from bead_volume import SCALE
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import ImageInspection
from rack_bead_focus import Inconclusive


def decoded(raw):
    with Image.open(BytesIO(raw)) as im:
        a = np.asarray(im, dtype=float)
    if a.shape != (48, 48) or a.min() < 0 or a.max() > 4095:
        raise ValueError("invalid 12-bit sensor image")
    return a


def features(a):
    bg = np.median(a)
    noise = max(1, 1.4826 * np.median(abs(a - bg)))
    s = gaussian_filter(a - bg, 1)
    y, x = np.where((s == maximum_filter(s, 7)) & (s >= 8 * noise))
    return sorted(
        ([int(i), int(j), float(s[j, i])] for i, j in zip(x, y)), key=lambda v: -v[2]
    )


def edge_direction(peaks):
    if not peaks:
        return None
    x, y, strength = peaks[0]
    sides = lambda x, y: [x <= 2, x >= 45, y <= 2, y >= 45]
    hit = sides(x, y)
    if sum(hit) != 1 or any(
        sides(i, j) != hit for i, j, v in peaks[1:] if v >= 0.65 * strength
    ):
        return None
    side = hit.index(True)
    return ("stage_x", "stage_y")[side // 2], (-1, 1)[side % 2]


def overlap(before, after, shift):
    # A position (x,y) in the second exposure sees (x+dx,y+dy) in the first.
    yy, xx = np.indices(after.shape, dtype=float)
    x, y = xx + shift[0], yy + shift[1]
    keep = (x >= 1) & (x <= 46) & (y >= 1) & (y <= 46)
    if keep.sum() < 48 * 24:
        return None
    old = map_coordinates(before, [y[keep], x[keep]], order=1)
    new = after[keep]
    if min(np.std(old), np.std(new)) < 1:
        return None
    return float(np.corrcoef(old, new)[0, 1])


class EdgeProbe(ImageInspection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.probe = {"moves": []}

    async def inspect(self, model, trace, decision):
        self.decision = decision
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(self.folder / "edge-probe.json", self.probe)

    def pixels(self, frame):
        raw = (self.folder / "frames" / (frame["frame_id"] + ".png")).read_bytes()
        if sha256(raw).hexdigest() != frame["sha256"]:
            raise Inconclusive("edge probe camera receipt mismatch")
        return decoded(raw)

    async def move_probe(self, axis, target, origin):
        await self.verify_pose("edge probe")
        if (
            not math.isfinite(target)
            or abs(target) > 60
            or abs(target - origin[axis]) > 42
        ):
            raise Inconclusive("edge probe outside local stage window")
        start = len(self.op.calls)
        burst = await self.turn(axis, target)
        self.probe["moves"].append(
            dict(
                call=start,
                command=round(target, 3),
                frames=[f["frame_id"] for f in burst],
                dials=dict(self.dials),
            )
        )
        if any(abs(self.dials[k] - v) > 0.10 for k, v in origin.items() if k != axis):
            raise Inconclusive("another dial changed during edge probe")
        return burst

    async def locate(self, model, trace):
        try:
            return await super().locate(model, trace)
        except Inconclusive:
            if (
                self.probe.get("axis")
                or not trace
                or trace[-1].get("frame_id") != self.last["frame_id"]
                or trace[-1].get("native_spot_fit", {}).get("reason")
                != "truncated fitting window"
            ):
                raise
        await self.verify_pose("edge reading")
        burst = next(
            c["result"] for c in reversed(self.op.calls) if c["name"] == "stream_frames"
        )
        initial = [self.pixels(f) for f in burst]
        directions = [edge_direction(features(a)) for a in initial]
        if not directions[0] or len(set(directions)) != 1:
            raise Inconclusive("edge direction not repeatable")
        axis, sign = directions[0]
        origin = dict(self.dials)
        request = origin[axis] + sign * 40
        if abs(request) > 60:
            raise Inconclusive("insufficient travel to inspect clipped feature")
        info = dict(
            axis=axis,
            start=origin,
            probe_target_deg=request,
            start_frames=[f["frame_id"] for f in burst],
            frame_id=self.last["frame_id"],
        )
        self.probe.update(info)
        prompt = (
            "A bright feature is clipped at one edge on three camera frames. Its identity is unknown. "
            "The diagnostic tool moves one stage by ten image pixels, acquires a wider view of this edge "
            "and returns to the initial dial. Select inspect_edge to measure, or hold. "
            + json.dumps(info)
        )
        action = await self.decision(model, prompt, ["inspect_edge", "hold"], trace)
        await self.verify_pose("edge diagnostic authorization")
        self.probe["decision_id"] = trace[-1]["result_id"]
        if action != "inspect_edge":
            raise Inconclusive("model declined the diagnostic stage probe")
        far = await self.move_probe(axis, request, origin)
        shift = [
            SCALE[i] * (self.dials[k] - origin[k])
            for i, k in enumerate(("stage_x", "stage_y"))
        ]
        self.probe.update(
            shift_px=shift,
            overlap=overlap(initial[-1], self.pixels(far[-1]), shift),
            revealed_peaks=features(self.pixels(far[-1])),
        )
        target = origin[axis]
        for _ in range(3):
            back = await self.move_probe(axis, target, origin)
            error = origin[axis] - self.dials[axis]
            if abs(error) <= 0.15:
                self.probe["restored"] = True
                break
            target += error
        if not self.probe.get("restored"):
            raise Inconclusive("edge probe return outside dial tolerance")
        shift = [
            SCALE[i] * (self.dials[k] - origin[k])
            for i, k in enumerate(("stage_x", "stage_y"))
        ]
        self.probe["return_overlap"] = overlap(
            initial[-1], self.pixels(back[-1]), shift
        )
        raise Inconclusive("edge probe recorded; specimen identity unconfirmed")


async def run(field, name):
    folder, profile = await selected_inspection(
        field, name, lambda _: partial(EdgeProbe, confirm_axes=True)
    )
    write_json(folder / "edge-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("field", choices=["zeiss-fs000", "zeiss-fs100"])
    cli.add_argument("name")
    a = cli.parse_args()
    if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
        cli.error("invalid episode name")
    asyncio.run(run(a.field, a.name))
