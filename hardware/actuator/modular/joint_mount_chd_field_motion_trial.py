"""Operate the installed microscope using a raw-image displacement check per wrist segment."""

import argparse
import asyncio
from functools import partial
import math
from pathlib import Path

import mujoco

from joint_mount_chd_roboflex_trial import acquire, acceptance
from joint_mount_chd_stepped_inspection import SteppedInspection
from joint_mount_chd_field_motion import inspect_burst


class FieldMotionInspection(SteppedInspection):
    def __init__(
        self, operator, *, stage_excursion=False, observe_only=False, **kwargs
    ):
        super().__init__(operator, **kwargs)
        self.rig = operator.rig
        self.operator = operator
        self.stage_excursion = stage_excursion
        self.observe_only = observe_only
        self.rows = []
        self.injection = {}
        self.device_drive = operator.drive_knob
        self.device_capture = self.rig.capture
        self.device_exposure = self.rig.exposure_dials

    async def observed_drive(self, knob, target):
        begin = len(self.operator.optical.calls)
        burst = await self.device_drive(knob, target)
        calls = [
            c
            for c in self.operator.optical.calls[begin:]
            if c["name"] == "stream_frames"
        ]
        if len(calls) != 1 or calls[0]["state"] != "completed":
            raise ValueError("missing moving camera operation")
        frames = calls[0]["result"]
        if not frames or (frames[0]["frame_id"], frames[-1]["frame_id"]) != (
            burst["first_frame"],
            burst["last_frame"],
        ):
            raise ValueError("wrong moving camera burst")
        row = inspect_burst(self.folder, frames, knob)
        self.rows.append(
            dict(operation=calls[0]["operation"], target_deg=target, **row)
        )
        if row["state"] != "within window" and not self.observe_only:
            raise ValueError("lateral specimen motion " + row["state"])
        return burst

    async def marked_capture(self, count):
        if (
            not self.injection
            and count == 8
            and self.rig.playing
            and self.rig.playing[0] == "focus"
        ):
            self.injection.update(start_sequence=self.rig.sequence, samples=[])
        return await self.device_capture(count)

    async def moving_stage(self):
        # Impose a temporary movement on the passive X dial during shutters 3–5.
        # The normal optical model and camera transport see the resulting position.
        shot = self.rig.sequence - self.injection.get(
            "start_sequence", self.rig.sequence
        )
        stage = self.rig.axes["stage_x"]
        if self.injection and shot in (3, 6):
            if shot == 3:
                self.injection["reference_rad"] = float(stage.data.qpos[1])
            stage.data.qpos[1] = self.injection["reference_rad"] + (
                math.radians(12) if shot == 3 else 0
            )
            mujoco.mj_forward(stage.model, stage.data)
        dial = await self.device_exposure()
        if self.injection and 1 <= shot <= 8:
            self.injection["samples"].append(
                dict(sequence=self.rig.sequence, stage_x_deg=dial["stage_x"])
            )
        return dial

    async def inspect(self, *args):
        self.operator.drive_knob = self.observed_drive
        if self.stage_excursion:
            self.rig.capture = self.marked_capture
            self.rig.exposure_dials = self.moving_stage
        try:
            return await super().inspect(*args)
        finally:
            self.operator.drive_knob = self.device_drive
            self.rig.capture = self.device_capture
            self.rig.exposure_dials = self.device_exposure
            acceptance.save(
                self.folder / "field-motion.json",
                dict(
                    enforced=not self.observe_only,
                    bursts=self.rows,
                    injection=self.injection,
                ),
            )


def extra_sources():
    return {
        n: Path(__file__).with_name(n)
        for n in ("joint_mount_chd_field_motion.py", Path(__file__).name)
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--stage-excursion", action="store_true")
    parser.add_argument(
        "--observe-only",
        action="store_true",
        help="comparison with endpoint-only control",
    )
    args = parser.parse_args()
    asyncio.run(
        acquire(
            args.folder,
            1,
            inspection_type=partial(
                FieldMotionInspection,
                stage_excursion=args.stage_excursion,
                observe_only=args.observe_only,
            ),
            extra_sources=extra_sources(),
        )
    )
