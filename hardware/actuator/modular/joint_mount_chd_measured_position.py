"""Supply a repeatable instrument measurement to the live decision agent."""

import argparse
import asyncio
from hashlib import sha256
import math

import numpy as np
from bead_volume import SCALE
from joint_mount_chd_axis_readout import eligible
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_registered_focus import TrackedFocus
from joint_mount_chd_registered_spot import window
from joint_mount_chd_strip_meter import assess, LETTERS, strips
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import ImageInspection
from rack_bead_focus import Inconclusive


def measure(views):
    meter = strips(views)
    bins = {key: LETTERS[m["bin"]] for key, m in zip(("x", "y"), meter, strict=True)}
    position, checks = assess(views, meter, bins)
    if position["status"] != "located":
        raise Inconclusive(checks["reason"])
    xy = [position["x"], position["y"]]
    # The selected native centroid must fall in the actual winning strip on
    # both axes at each shutter. A nearby but different feature cannot supply
    # a center solely because it is within the coarse five-pixel fit radius.
    for j, m in enumerate(meter):
        lo, hi = m["edges"][m["bin"] : m["bin"] + 2]
        if any(
            not lo - 0.5 <= s["centroid_xy"][j] <= hi - 0.5 for s in checks["shutters"]
        ):
            raise Inconclusive("centroid does not lie in the measured strip")
    return dict(xy=xy, meter=meter, checks=checks)


class MeterInspection(TrackedFocus):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        original = self.prompt_builder
        self.report = None

        def with_measurement(obs):
            if self.report and obs["frame_id"] == self.report["frame_id"]:
                obs = dict(obs, camera_measurement=self.report)
            return original(obs)

        self.prompt_builder = with_measurement

    async def locate(self, model, trace):
        self.report = None
        frame = self.last
        fid = frame["frame_id"]
        pose = dict(self.dials)

        def read_frame(f):
            raw = (self.folder / "frames" / (f["frame_id"] + ".png")).read_bytes()
            if sha256(raw).hexdigest() != f["sha256"]:
                raise Inconclusive("meter image differs from camera receipt")
            return raw

        raw = read_frame(frame)
        try:
            xy = await ImageInspection.locate(self, model, trace)
        except Inconclusive:
            self.require_healthy()
            reason = (
                trace[-1].get("native_spot_fit", {}).get("reason")
                if trace and trace[-1].get("frame_id") == fid
                else None
            )
            if reason not in self.fallback_reasons:
                raise
            await self.verify_pose("camera measurement")
            burst = next(
                c["result"]
                for c in reversed(self.op.calls)
                if c["name"] == "stream_frames"
            )
            if len(burst) != 3 or burst[-1] != frame:
                raise Inconclusive("missing stationary camera burst")
            views = [read_frame(f) for f in burst]
            evidence = dict(frame_ids=[f["frame_id"] for f in burst])
            if reason == "model and native positions differ" and eligible(
                self.returned_focus, pose, self.score
            ):
                evidence["focus_reference"] = self.returned_focus
            elif self.anchor:
                anchor, old = self.anchor
                views = [
                    window(
                        v,
                        old,
                        anchor["xy"],
                        anchor["dials"],
                        pose,
                        calibrated_gain=True,
                    )[0]
                    for v in views
                ]
                evidence["tracking_anchor"] = anchor
            else:
                raise
            reading = measure(views)
            xy = reading["xy"]
            self.report = dict(
                frame_id=fid,
                source="three stationary sensor exposures",
                center_px=xy,
                minimum_strip_margin=[round(m["gap"], 4) for m in reading["meter"]],
                shutter_centers_px=[
                    s["centroid_xy"] for s in reading["checks"]["shutters"]
                ],
                visual_ruler_status=reason,
            )
            trace[-1]["instrument_reading"] = dict(
                **evidence, **reading, reported=self.report
            )
        if self.anchor:
            a = self.anchor[0]
            predicted = np.array(a["xy"]) - [
                SCALE[i] * (pose[k] - a["dials"][k])
                for i, k in enumerate(("stage_x", "stage_y"))
            ]
            if math.dist(xy, predicted) > 2.5:
                raise Inconclusive("new optical observation lost the tracked bead")
        self.anchor = (dict(frame_id=fid, xy=xy, dials=pose), raw)
        return xy


async def run(field, name):
    folder, profile = await selected_inspection(
        field, name, lambda _: MeterInspection, reference_field="zeiss-fs000"
    )
    write_json(folder / "meter-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "field",
        choices=(
            "zeiss-fs050",
            "zeiss-fs000",
            "zeiss-fw040",
            "zeiss-lls7",
            "zeiss-fs100",
        ),
    )
    cli.add_argument("name")
    a = cli.parse_args()
    if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
        cli.error("invalid episode name")
    asyncio.run(run(a.field, a.name))
