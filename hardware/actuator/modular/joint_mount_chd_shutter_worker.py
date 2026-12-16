"""Acquire a native camera burst on an event loop independent of the arm and model."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

import numpy as np

from gige_transport import GigECamera
from joint_mount_chd_roboflex_trial import acceptance
from joint_mount_chd_shutter_coverage import Scene
from joint_mount_chd_shutter_native import capture


def native_camera(executable, *, sensor_clock=False):
    return GigECamera(
        executable,
        serial="HMSbead01",
        exposure_ms=lambda: 5,
        side=48,
        timed_shutter=True,
        mono12=True,
        shared_frames=True,
        live_shutter=True,
        roi_poll_hz=1000,
        jumbo=True,
        sensor_clock=sensor_clock,
    )


async def acquire_native(executable, folder):
    request = json.loads((folder / "camera-request.json").read_bytes())
    scene = Scene(
        request["field"], live_frames=request["frames"], live_dials=request["dials"]
    )
    async with native_camera(executable) as camera:
        await camera.transfer(
            1, np.zeros((48, 48), np.uint16), fill_window=lambda a, b: None
        )
        await capture(
            scene,
            request["field"],
            10,
            5,
            camera,
            request["fixture"],
            folder / "timed-focus",
            1,
            True,
            True,
        )


async def collect(executable, folder, fixture, frames, dials):
    acceptance.save(
        folder / "camera-request.json",
        dict(
            field="bright",
            fixture=fixture,
            frames=frames,
            dials={f["frame_id"]: dials[f["frame_id"]] for f in frames},
        ),
    )
    with (folder / "camera-worker.log").open("wb") as log:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).resolve()),
            str(executable.resolve()),
            str(folder.resolve()),
            env=dict(
                os.environ,
                PYTHONPATH=os.pathsep.join(
                    str(Path(item).resolve()) for item in sys.path if item
                ),
            ),
            stdout=log,
            stderr=log,
        )
        try:
            if await asyncio.wait_for(process.wait(), 30):
                raise RuntimeError("native acquisition worker failed")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("executable", type=Path)
    p.add_argument("folder", type=Path)
    args = p.parse_args()
    asyncio.run(acquire_native(args.executable, args.folder))
