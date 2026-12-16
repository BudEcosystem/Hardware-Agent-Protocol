"""External agents choose an exposure; stale integrating frames cannot enter the accepted images."""

import asyncio
from collections import deque
from contextlib import AsyncExitStack
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

from triAct.camera.test_camera import Double, Handle
from .test_field_optics import installed_field, ClientSession

if ClientSession:
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client


class MeteredHandle(Handle):
    def put_ExpoTime(self, us):
        self.previous = self.get_RealExpoTime() if hasattr(self, "exposure") else us
        super().put_ExpoTime(us)

    def get_RealExpoTime(self):
        # A quantizing sensor with timing reported on each acquired exposure.
        return 8 * (self.exposure // 8)

    def put_Option(self, key, value):
        if key != self.sdk.TOUPCAM_OPTION_FLUSH:
            return super().put_Option(key, value)
        self.flushed += 1
        assert value == 3
        actual = self.get_RealExpoTime()
        # The SDK can still deliver an earlier integrating frame after its flush barrier.
        self.frames = deque()
        self.frame_times = {}
        for us in [self.previous, self.previous, actual, actual]:
            self.sdk.sequence += 1
            seq = self.sdk.sequence
            raw = self.sdk.frame_source(seq)
            pixels = np.frombuffer(raw, dtype="<u2").astype(float)
            scaled = (
                np.clip(np.rint(40 + pixels * us / 10000), 0, 4095)
                .astype("<u2")
                .tobytes()
            )
            self.frames.append((seq, seq * 10000, 15, scaled))
            self.frame_times[seq] = us
        self.previous = actual
        self._signal()

    def PullImageV4(self, buf, still, bits, rowPitch, info):
        super().PullImageV4(buf, still, bits, rowPitch, info)
        info.v3.expotime = self.frame_times.get(info.v3.seq, self.get_RealExpoTime())


class MeteredCamera(Double):
    def Open(self, selected):
        assert selected == self.selected
        cam = MeteredHandle(self)
        self.opens.append(cam)
        return cam


class CameraExposure(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(ClientSession, "optional MCP")
    async def test_agent_times_brighter_and_darker_frames_and_default_recovers(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, api, rid, origin = await installed_field(
                st, root, camera_factory=MeteredCamera
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            log = st.enter_context(open(os.devnull, "w"))
            channels = await st.enter_async_context(stdio_client(params, errlog=log))
            client = await st.enter_async_context(ClientSession(*channels))
            await client.initialize()
            pose = await api.command(
                rid,
                "limits",
                "read",
                "Read this camera’s selectable exposure interval.",
            )
            self.assertEqual(
                pose["camera_exposure_limits"],
                dict(min_us=50, max_us=500000, default_us=10000),
            )
            opts = dict(
                run_id=rid,
                reason="Measure the camera response to a temporary integration time.",
            )
            bad = await client.call_tool(
                "capture_at_exposure", dict(opts, key="too-long", exposure_us=500001)
            )
            self.assertTrue(bad.isError)
            self.assertFalse(list((root / "camera/frames").glob("*/sensor.raw")))
            samples = []
            for tool, requested in [("capture_at_exposure", 3011), ("capture_stage_reference", 7021)]:
                args = dict(
                    opts, key="exposure-" + str(requested), exposure_us=requested
                )
                timed = await client.call_tool(tool, args)
                self.assertFalse(timed.isError, str(timed.content[0])[:800])
                frame = timed.structuredContent["result"]
                meta = frame["sensor"]
                actual = (requested // 8) * 8
                proof = meta["exposure_trial"]
                self.assertEqual(frame["operation"]["action"], "capture_at_exposure")
                self.assertEqual(meta["requested_exposure_us"], requested)
                self.assertEqual(meta["exposure_us"], actual)
                self.assertEqual(meta["restored_exposure_us"], 10000)
                self.assertEqual(proof["restored"]["frame_exposure_us"], 10000)
                self.assertGreaterEqual(proof["requested"]["discarded_frames"], 1)
                self.assertEqual(meta["exposure_source"], "frame_info")
                association = frame["objective_identity"]
                self.assertEqual(
                    association["before"]["seat_epoch"],
                    association["after"]["seat_epoch"],
                )
                self.assertEqual(association["pixel_sha256"], meta["sha256"])
                stage = frame.get("stage_reference")
                if tool == "capture_stage_reference":
                    self.assertEqual(stage["custody"]["stage"], "ruled-reference")
                    self.assertEqual(set(stage["spindles"]), {f"AX{i:02}" for i in range(1, 10)})
                else:
                    self.assertIsNone(stage)
                fid = meta["frame_id"]
                raw = (root / "camera/frames" / fid / "sensor.raw").read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), meta["sha256"])
                samples.append(
                    dict(
                        sensor=meta,
                        mean_counts=float(np.frombuffer(raw, dtype="<u2").mean()),
                        objective=association["barrel_id"],
                        witnessed_stage=stage,
                    )
                )
                replay = await client.call_tool(tool, args)
                self.assertEqual(replay.structuredContent, timed.structuredContent)
            base = await api.command(
                rid,
                "default",
                "capture",
                "Verify the previous fixed exposure is back in ordinary use.",
            )
            meta = base["sensor"]
            self.assertEqual(meta["exposure_us"], 10000)
            self.assertEqual(meta["requested_exposure_us"], 10000)
            raw = (
                root / "camera/frames" / meta["frame_id"] / "sensor.raw"
            ).read_bytes()
            baseline = float(np.frombuffer(raw, dtype="<u2").mean())
            self.assertTrue(
                samples[0]["mean_counts"] < samples[1]["mean_counts"] < baseline
            )
            self.assertEqual(
                len(list((root / "camera/frames").glob("*/sensor.raw"))), 3
            )
            self.assertTrue(
                all(node["supplied_port"] == 0 for node in field.records.values())
            )
            if out := os.environ.get("TRIACT_CAMERA_EXPOSURE_REVIEW"):
                Path(out).write_text(
                    json.dumps(
                        dict(
                            evidence="native SDK and motion fixture",
                            selected=samples,
                            baseline=dict(sensor=meta, mean_counts=baseline),
                        ),
                        indent=2,
                    )
                    + "\n"
                )
            await api.command(
                rid,
                "done",
                "finish",
                "Both requested integrations and the fixed exposure were witnessed.",
            )
