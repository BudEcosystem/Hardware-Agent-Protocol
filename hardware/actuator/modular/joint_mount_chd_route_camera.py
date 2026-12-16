"""Acquire multiple instrument segments on one native GigE camera connection."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

import numpy as np

from joint_mount_chd_roboflex_trial import acceptance
from joint_mount_chd_shutter_coverage import Scene
from joint_mount_chd_shutter_native import capture
from joint_mount_chd_shutter_worker import native_camera


async def serve(executable, root, sensor_clock):
    async with native_camera(executable, sensor_clock=sensor_clock) as camera:
        sequence = 1
        await camera.transfer(
            sequence, np.zeros((48, 48), np.uint16), fill_window=lambda a, b: None
        )
        print(json.dumps({"ready": True, "serial": camera.observed_serial}), flush=True)
        number = 0
        while command := await asyncio.to_thread(sys.stdin.buffer.readline):
            if json.loads(command) != number:
                raise ValueError("out-of-order camera request")
            folder = root / str(number)
            req = json.loads((folder / "request.json").read_bytes())
            scene = Scene(
                req["field"],
                live_frames=req["frames"],
                live_dials=req["dials"],
                slip_axis=req["slip_axis"],
                shaft_trace=req.get("shaft_trace"),
            )
            sequence = await capture(
                scene,
                req["field"],
                10,
                5,
                camera,
                req["fixture"],
                folder / "native",
                sequence,
                True,
                True,
            )
            print(
                json.dumps({"segment": number, "last_sequence": sequence}), flush=True
            )
            number += 1


class CameraSession:
    def __init__(self, root, executable, *, sensor_clock=False):
        self.sensor_clock = sensor_clock
        self.root = root
        self.executable = executable
        self.child = None
        self.log = None
        self.count = 0

    async def open(self):
        self.root.mkdir()
        self.log = (self.root / "worker.log").open("wb")
        try:
            self.child = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(__file__).resolve()),
                str(self.executable.resolve()),
                str(self.root.resolve()),
                *(["--sensor-clock"] if self.sensor_clock else []),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=self.log,
                env=dict(
                    os.environ,
                    PYTHONPATH=os.pathsep.join(
                        str(Path(item).resolve()) for item in sys.path if item
                    ),
                ),
            )
            hello = await self.response()
            if hello != {"ready": True, "serial": "HMSbead01"}:
                raise RuntimeError("native route camera failed to enroll")
        except BaseException:
            await self.close()
            raise

    async def response(self):
        line = await asyncio.wait_for(self.child.stdout.readline(), 30)
        if not line:
            raise RuntimeError("native camera worker closed before its measurement")
        return json.loads(line)

    async def measure(self, req):
        folder = self.root / str(self.count)
        folder.mkdir()
        acceptance.save(folder / "request.json", req)
        self.child.stdin.write(f"{self.count}\n".encode())
        await self.child.stdin.drain()
        reply = await self.response()
        if reply["segment"] != self.count:
            raise ValueError("camera reported a different segment")
        self.count += 1
        return folder

    async def close(self):
        try:
            if self.child is not None and self.child.returncode is None:
                self.child.stdin.close()
                try:
                    await asyncio.wait_for(self.child.wait(), 8)
                finally:
                    if self.child.returncode is None:
                        self.child.kill()
                        await self.child.wait()
        finally:
            if self.log:
                self.log.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("executable", type=Path)
    p.add_argument("root", type=Path)
    p.add_argument("--sensor-clock", action="store_true")
    a = p.parse_args()
    asyncio.run(serve(a.executable, a.root, a.sensor_clock))
