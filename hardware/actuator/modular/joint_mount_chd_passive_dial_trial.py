"""Displace the idle stage dial on the first moving shutter of a focus work order."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
import importlib.util
import math
from pathlib import Path

import mujoco
from joint_mount_chd_workcell_mount_trial import (
    acceptance,
    CASE,
    INSTALLATION,
    InclinedMount,
    model_digest,
)
from joint_mount_chd_camera_steps import CameraSteps
from joint_mount_chd_refusal_readback import ReadbackInspection
from joint_mount_chd_stepped_fields import OUT

PRIOR = OUT.parent / "camera-loss/freshness-step-controller.py"


def original_steps():
    spec = importlib.util.spec_from_file_location(
        "retained_freshness_controller", PRIOR
    )
    source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)
    return source.CameraSteps


class DisplacedDial(ReadbackInspection):
    def __init__(self, operator, *, baseline, **kwargs):
        super().__init__(operator, **kwargs)
        self.steps = (original_steps() if baseline else CameraSteps)(
            operator, self.folder
        )
        self.rig = operator.rig
        self.device_capture = self.rig.capture
        self.disturbance = None

    async def disturbed_capture(self, count):
        if self.disturbance is None and self.rig.playing and count == 8:
            knob, _, sample = self.rig.playing
            if knob != "focus":
                raise ValueError("Fixture requires a focus work order")
            before = self.rig.dials()
            stage = self.rig.axes["stage_x"]
            # A prescribed slip on the unengaged output dial, at the instrument.
            stage.data.qpos[1] += math.radians(0.8)
            mujoco.mj_forward(stage.model, stage.data)
            self.disturbance = dict(
                knob=knob,
                sequence=self.rig.sequence,
                sample=sample,
                before=before,
                after=self.rig.dials(),
            )
        return await self.device_capture(count)

    async def inspect(self, *args):
        self.rig.capture = self.disturbed_capture
        self.steps.op.drive_knob = self.steps.drive
        try:
            return await super().inspect(*args)
        finally:
            self.steps.op.drive_knob = self.steps.original
            self.rig.capture = self.device_capture
            acceptance.save(self.folder / "stage-slip.json", self.disturbance)
            acceptance.save(self.folder / "camera-steps.json", self.steps.records)


async def run(out, baseline):
    assert model_digest() == acceptance.CHECKPOINT
    out.mkdir(parents=True, exist_ok=False)
    mount = InclinedMount(2, 170)
    token = INSTALLATION.set(mount)
    controller = (
        PRIOR
        if baseline
        else Path(__file__).with_name("joint_mount_chd_camera_steps.py")
    )
    rec = dict(
        baseline=baseline,
        checkpoint=acceptance.CHECKPOINT,
        controller_sha256=acceptance.digest(controller),
        fixture_sha256=acceptance.digest(Path(__file__)),
        started_at=datetime.now(timezone.utc).isoformat(),
        state="started",
    )
    try:
        acceptance.save(out / "run.json", rec)
        rec["capture"] = await acceptance.run_case(
            CASE, out, inspection_type=partial(DisplacedDial, baseline=baseline)
        )
        rec["state"] = "acquired"
    except BaseException as exc:
        rec.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        rec["ended_at"] = datetime.now(timezone.utc).isoformat()
        acceptance.save(out / "run.json", rec)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--baseline", action="store_true")
    a = p.parse_args()
    asyncio.run(run(a.output.resolve(), a.baseline))
