"""Drop a simulated camera burst at the device endpoint during a leased knob turn."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent / "workcell/microscope_acceptance"))
import acceptance

acceptance.sources()
from joint_mount_chd_camera_steps import CameraSteps
from bhms import DeviceFault
from joint_mount_chd_refusal_readback import ReadbackInspection
from joint_mount_chd_workcell_mount_trial import (
    CASE,
    INSTALLATION,
    InclinedMount,
    model_digest,
)


class CameraOutage(ReadbackInspection):
    def __init__(self, operator, *, mode, **settings):
        super().__init__(operator, **settings)
        self.rig = operator.rig
        self.device_capture = self.rig.capture
        self.persistent = mode == "persistent"
        self.drop_at = 2 if mode == "stepped-second" else 1
        self.moving_bursts = 0
        self.steps = (
            CameraSteps(operator, self.folder) if mode.startswith("stepped") else None
        )
        self.losses = []

    async def capture_or_disconnect(self, count):
        play = self.rig.playing
        if play is not None and count == 8:
            self.moving_bursts += 1
        if (
            not self.losses
            and play is not None
            and count == 8
            and self.moving_bursts == self.drop_at
        ) or (self.persistent and self.losses):
            self.losses.append(
                dict(
                    count=count,
                    camera_sequence=self.rig.sequence,
                    playback_knob=play[0] if play else None,
                    next_sample=play[2] if play else None,
                    dials=self.rig.dials(),
                )
            )
            raise DeviceFault(
                "simulated camera link unavailable",
                effect="none",
                proof="camera rejected the read-only burst before delivery",
            )
        return await self.device_capture(count)

    async def inspect(self, *args):
        if self.steps:
            self.steps.op.drive_knob = self.steps.drive
        self.rig.capture = self.capture_or_disconnect
        try:
            return await super().inspect(*args)
        finally:
            if self.steps:
                self.steps.op.drive_knob = self.steps.original
                acceptance.save(self.folder / "camera-steps.json", self.steps.records)
            self.rig.capture = self.device_capture
            acceptance.save(self.folder / "camera-fault-injection.json", self.losses)


async def run(path, mode):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("model checkpoint differs")
    path.mkdir(parents=True, exist_ok=False)
    mount = InclinedMount(2, 170)
    token = INSTALLATION.set(mount)
    receipt = dict(
        state="started",
        mode=mode,
        started_at=datetime.now(timezone.utc).isoformat(),
        model=acceptance.CHECKPOINT,
        inclination_deg=2,
        azimuth_deg=170,
        sources={
            p.name: acceptance.digest(p)
            for p in [
                Path(__file__),
                *[
                    Path(__file__).with_name(name)
                    for name in (
                        "joint_mount_chd_camera_loss.py",
                        "joint_mount_chd_camera_steps.py",
                        "joint_mount_chd_refusal_readback.py",
                        "joint_mount_chd_refusal_state.py",
                        "joint_mount_chd_workcell_mount.py",
                    )
                ],
                Path(acceptance.__file__),
            ]
        },
    )
    try:
        acceptance.save(path / "run.json", receipt)
        receipt["case"] = await acceptance.run_case(
            CASE,
            path,
            inspection_type=partial(CameraOutage, mode=mode),
        )
        receipt["state"] = "acquired"
    except BaseException as exc:
        receipt.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        receipt["ended_at"] = datetime.now(timezone.utc).isoformat()
        acceptance.save(path / "run.json", receipt)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "mode", choices=["transient", "persistent", "stepped-first", "stepped-second"]
    )
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    asyncio.run(run(args.output.resolve(), args.mode))
