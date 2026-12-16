"""Deterministic native SDK contract double plus a strict BHMS loopback client."""

import asyncio
import ctypes
import hashlib
import json
import multiprocessing
import os
import struct
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from bhms.client import Client

from .endpoint import DEVICE, build_server, snap
from .owner import CameraError, CameraOwner, OwnerLock, inventory, load_sdk


class HResult(Exception):
    def __init__(self, hr):
        self.hr = hr
        super().__init__(f"hr={hr:#x}")


class Double:
    # Subset of Toupcam SDK 60.33015.20261024 called by the driver.
    TOUPCAM_EVENT_IMAGE = 4
    TOUPCAM_EVENT_ERROR = 0x80
    TOUPCAM_EVENT_DISCONNECTED = 0x81
    TOUPCAM_EVENT_NOFRAMETIMEOUT = 0x82
    TOUPCAM_EVENT_NOPACKETTIMEOUT = 0x85
    TOUPCAM_OPTION_RAW = 4
    TOUPCAM_OPTION_BITDEPTH = 6
    TOUPCAM_OPTION_FLUSH = 0x3D
    TOUPCAM_OPTION_DUMP_CFG = 0x3F
    TOUPCAM_OPTION_UPSIDE_DOWN = 0x23
    TOUPCAM_OPTION_ROTATE = 0x18
    TOUPCAM_OPTION_PIXEL_FORMAT = 0x1A
    TOUPCAM_PIXELFORMAT_RAW8 = 0
    TOUPCAM_PIXELFORMAT_RAW12 = 2
    TOUPCAM_OPTION_ZERO_PADDING = 0x78
    TOUPCAM_FRAMEINFO_FLAG_SEQ = 1
    TOUPCAM_FRAMEINFO_FLAG_TIMESTAMP = 2
    TOUPCAM_FRAMEINFO_FLAG_EXPOTIME = 4
    TOUPCAM_FRAMEINFO_FLAG_EXPOGAIN = 8
    E_PENDING = 0x8000000A
    HRESULTException = HResult

    def __init__(self, *, size=(3, 2), frame_source=None):
        self.Toupcam = self
        self.serial = "GEMKO-TEST-0001"
        self.selected = "opaque/Test_2"
        self.available = ["unrelated", self.selected]
        self.scripts = deque()
        self.size, self.frame_source = size, frame_source
        self.sequence = 0
        self.last_payload = None
        self.opens = []
        self.depth = 12
        self.pattern = "RGGB"
        self.packed = False
        self.busy = self.fail_start = False

    @staticmethod
    def ToupcamFrameInfoV4():
        return SimpleNamespace(v3=SimpleNamespace())

    def EnumV2(self):
        model = SimpleNamespace(name="SDK double", res=[SimpleNamespace(width=self.size[0], height=self.size[1])])
        return [SimpleNamespace(displayname="fixture", model=model, id=i) for i in self.available]

    def Open(self, selected):
        if selected != self.selected:
            raise AssertionError("Unexpected attempt to open another camera")
        if self.busy:
            return None
        handle = Handle(self)
        self.opens.append(handle)
        return handle

    def Version(self):
        return b"fixture-60.33015"


class Handle:
    def __init__(self, sdk):
        self.sdk = sdk
        self.options = {}
        self.exposure_writes = []
        self.frames = deque()
        self.flushed = self.pulls = self.stops = self.closes = 0
        self.event = None
        self.closed = threading.Event()

    def put_Option(self, key, value):
        self.options[key] = value
        if key == self.sdk.TOUPCAM_OPTION_FLUSH:
            assert value == 3
            self.flushed += 1
            # Replace any previously buffered exposure with the programmed post-flush stream.
            if self.sdk.frame_source is None:
                self.frames = deque(self.sdk.scripts.popleft())
            else:
                start = self.sdk.sequence + 1
                self.sdk.sequence += 2
                self.frames = deque((s, s*10_000, 15, self.sdk.frame_source(s)) for s in (start, start+1))
            self._signal()

    def get_Option(self, key):
        if key == self.sdk.TOUPCAM_OPTION_PIXEL_FORMAT:
            return 12 if self.sdk.packed else (0 if self.sdk.depth == 8 else 2)
        return self.options[key]

    def _signal(self):
        if self.frames:
            if self.frames[0] == "disconnect":
                self.frames.popleft()
                self.event(self.sdk.TOUPCAM_EVENT_DISCONNECTED, self.context)
            else:
                self.event(self.sdk.TOUPCAM_EVENT_IMAGE, self.context)

    def StartPullModeWithCallback(self, fun, ctx):
        if self.sdk.fail_start:
            raise HResult(0x8007001F)
        self.event, self.context = fun, ctx
        self.frames = deque([(12345, 54321, 15, 0)])
        self._signal()  # Queued before any request.

    def PullImageV4(self, buf, still, bits, rowPitch, info):
        assert (still, bits, rowPitch) == (0, 0, -1)
        self.pulls += 1
        frame = self.frames.popleft()
        if frame == "pending":
            self._signal()
            raise HResult(self.sdk.E_PENDING)
        seq, stamp, flags, value, *reported = frame
        raw = value if isinstance(value, bytes) else struct.pack(
            "=6" + ("B" if self.sdk.depth == 8 else "H"), *[value + i for i in range(6)]
        )
        self.sdk.last_payload = raw
        ctypes.memmove(buf, raw, len(raw))
        info.v3 = SimpleNamespace(
            width=self.sdk.size[0], height=self.sdk.size[1], flag=flags, seq=seq, timestamp=stamp, expotime=reported[0] if reported else self.get_RealExpoTime(), expogain=106
        )
        self._signal()

    def get_RawFormat(self):
        return int.from_bytes(self.sdk.pattern.encode(), "little"), self.sdk.depth

    def MaxBitDepth(self):
        return self.sdk.depth

    def SerialNumber(self):
        return self.sdk.serial

    def FwVersion(self):
        return "fake-firmware"

    def get_FinalSize(self):
        return self.sdk.size

    def get_Resolution(self, r):
        assert r == 0
        return self.sdk.size

    def put_eSize(self, r):
        assert r == 0

    def put_HFlip(self, val):
        assert val == 0

    def put_VFlip(self, val):
        assert val == 0

    def get_ExpTimeRange(self):
        return (50, 500_000, 10_000)

    def put_ExpoTime(self, t):
        self.exposure = t
        self.exposure_writes.append(t)

    def get_ExpoTime(self):
        return self.exposure

    def get_RealExpoTime(self):
        return max(1,self.exposure - 124)

    def get_ExpoAGain(self):
        return 104

    def put_RealTime(self, r):
        assert r == 1

    def put_AutoExpoEnable(self, on):
        self.auto = on

    def get_AutoExpoEnable(self):
        return self.auto

    def Stop(self):
        self.stops += 1

    def Close(self):
        self.closes += 1
        self.closed.set()


def independent_lock(lock_dir, selected, results):
    lock = OwnerLock(selected, lock_dir)
    try:
        lock.acquire()
    except CameraError:
        results.put("busy")
    else:
        lock.release()
        results.put("acquired")


class CameraTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sdk = Double()

    def camera(self, **kwargs):
        return CameraOwner(
            self.sdk,
            kwargs.pop("camera_id", self.sdk.selected),
            kwargs.pop("output", self.root),
            lock_dir=self.root / "locks",
            timeout_s=kwargs.pop("timeout_s", 1),
            **kwargs,
        )

    def test_unmodified_sensor_bytes_identity_timing_and_stale_rejection(self):
        self.sdk.scripts.extend(
            [
                [
                    "pending",
                    (0xFFFFFFFE, 100, 15, 0),
                    (0xFFFFFFFE, 100, 15, 222),
                    (0xFFFFFFFD, 101, 15, 111),
                    (0xFFFFFFFF, 99, 15, 333),
                    (0xFFFFFFFF, 110, 15, 4040),
                ],
                [(0xFFFFFFFF, 110, 15, 50), (0, 120, 15, 20), (1, 130, 3, 4040)],
            ]
        )
        with self.camera() as owner:
            a = owner.capture("op-one")
            b = owner.capture("op-two")
        expected = struct.pack("=6H", *range(4040, 4046))
        for result in (a, b):
            self.assertEqual((self.root / result["raw"]).read_bytes(), expected)
            self.assertEqual(hashlib.sha256(expected).hexdigest(), result["sha256"])
        self.assertEqual((a["sequence"], b["sequence"]), (0xFFFFFFFF, 1))
        self.assertEqual((a["exposure_us"], b["exposure_us"]), (9876, 10000))
        self.assertEqual(
            (a["exposure_source"], b["exposure_source"]), ("frame_info", "configured_readback")
        )
        m = json.loads((self.root / b["metadata"]).read_text())
        self.assertEqual(
            (m["barrier_sequence"], m["barrier_device_timestamp_us"], m["device_timestamp_us"]),
            (0, 120, 130),
        )
        self.assertEqual(
            (m["fourcc"], m["valid_bits"], m["storage_bits"], m["row_padding_bytes"]),
            ("RGGB", 12, 16, 0),
        )
        self.assertEqual(
            (m["camera_id"], m["serial"], m["model"], m["sdk_version"]),
            (self.sdk.selected, self.sdk.serial, "SDK double", "fixture-60.33015"),
        )
        self.assertEqual(m["gain_pct"], 104)
        self.assertLessEqual(m["request_utc"], m["pull_utc"])
        self.assertEqual(a["stream_epoch"], b["stream_epoch"])
        self.assertNotEqual(a["frame_id"], b["frame_id"])
        h = self.sdk.opens[0]
        self.assertEqual((h.pulls, h.flushed, h.stops, h.closes), (9, 2, 1, 1))

    def test_explicit_selection_cross_process_ownership_and_native_busy(self):
        self.assertEqual(inventory(self.sdk)[0]["camera_id"], "unrelated")
        self.assertFalse(self.sdk.opens)
        with self.assertRaisesRegex(CameraError, "absent"):
            with self.camera(camera_id="missing"):
                pass
        with self.camera():
            with self.assertRaisesRegex(CameraError, "owned"):
                with self.camera(output=self.root / "second"):
                    pass
            ctx = multiprocessing.get_context("spawn")
            results = ctx.Queue()
            child = ctx.Process(
                target=independent_lock, args=(self.root / "locks", self.sdk.selected, results)
            )
            child.start()
            child.join(5)
            self.assertEqual(child.exitcode, 0)
            self.assertEqual(results.get(timeout=1), "busy")
            results.close()
        self.assertEqual(len(self.sdk.opens), 1)
        self.sdk.busy = True
        with self.assertRaisesRegex(CameraError, "could not open"):
            with self.camera():
                pass
        self.sdk.busy = False
        with self.camera():
            pass

    def test_8bit_timestamp_only_and_seq_only(self):
        self.sdk.depth = 8
        self.sdk.pattern = "YYYY"
        for flags in (1, 2):
            self.sdk.scripts.append([(21, 8, flags, 8), (22, 9, flags, 44)])
            with self.camera() as owner:
                frame = owner.capture("op")
                self.assertEqual(frame["valid_bits"], 8)
                self.assertEqual((self.root / frame["raw"]).read_bytes(), bytes(range(44, 50)))
                self.assertEqual(frame["sequence"], 22 if flags & 1 else None)
                self.assertEqual(frame["device_timestamp_us"], 9 if flags & 2 else None)

    def test_disconnect_releases_handle_reopens_and_fences_serial_and_old_events(self):
        self.sdk.scripts.extend([[(7, 100, 15, 8), "disconnect"], [(0, 0, 3, 4), (1, 10, 3, 5)]])
        with self.camera() as owner:
            old_epoch = owner.epoch
            with self.assertRaisesRegex(CameraError, "SDK event"):
                owner.capture("lost")
            old = self.sdk.opens[0]
            self.assertTrue(old.closed.wait(1))
            self.assertFalse((self.root / "frames").exists())
            self.sdk.serial = "WRONG"
            with self.assertRaisesRegex(CameraError, "serial"):
                owner.capture("wrong")
            self.assertTrue(self.sdk.opens[-1].closed.wait(1))
            self.sdk.serial = "GEMKO-TEST-0001"
            result = owner.capture("recovered")
            self.assertNotEqual(result["stream_epoch"], old_epoch)
            old.event(self.sdk.TOUPCAM_EVENT_ERROR, old.context)
            self.assertEqual(owner.connection, "streaming")
            self.sdk.opens[-1].event(self.sdk.TOUPCAM_EVENT_ERROR, self.sdk.opens[-1].context)
            self.assertTrue(self.sdk.opens[-1].closed.wait(1))
            self.assertEqual(owner.connection, "disconnected")

    def test_stall_missing_ids_format_and_start_failure(self):
        self.sdk.fail_start = True
        with self.assertRaises(HResult):
            with self.camera():
                pass
        self.assertTrue(self.sdk.opens[-1].closed.wait(1))
        self.sdk.fail_start = False
        self.sdk.pattern = "RGB8"
        with self.assertRaisesRegex(CameraError, "Unsupported raw"):
            with self.camera():
                pass
        self.sdk.pattern = "BGGR"
        self.sdk.packed = True
        with self.assertRaisesRegex(CameraError, "unpacked"):
            with self.camera():
                pass
        self.sdk.packed = False
        self.sdk.scripts.extend(
            [[(12, 12, 3, 0), (12, 12, 3, 1)], [(1, 2, 0, 0)], [(0, 0, 1, 0), (1, 1, 3, 0)]]
        )
        with self.camera(timeout_s=0.05) as owner:
            for msg in ("Timed out", "neither", "flags changed"):
                with self.assertRaisesRegex(CameraError, msg):
                    owner.capture("rejected")
                self.assertFalse((self.root / "frames").exists())
                self.assertEqual(owner.connection, "disconnected")

    @unittest.skipIf(os.name == "nt", "Unix loopback transport")
    def test_strict_bhms_replay_failure_and_reconnect(self):
        self.sdk.scripts.extend(
            [[(1, 10, 15, 0), (2, 20, 15, 2)], ["disconnect"], [(0, 0, 15, 0), (1, 10, 15, 1)]]
        )

        async def exercise():
            with self.camera() as owner:
                target = "unix:" + str(self.root / "camera.sock")
                server = build_server(owner)
                listener = await server.listen(target)
                try:
                    async with await Client.connect(target, strict=True) as session:
                        desc = await session.devices_describe(DEVICE)
                        self.assertIn("capture", str(desc.description))
                        self.assertEqual(
                            (await session.properties_read(DEVICE, "camera_id")).observation.value,
                            self.sdk.selected,
                        )
                        first = await snap(target, "frame-01")
                        self.assertEqual(first, await snap(target, "frame-01"))
                        self.assertEqual(self.sdk.opens[0].pulls, 2)
                        with self.assertRaisesRegex(CameraError, "failed"):
                            await snap(target, "frame-02")
                        self.assertEqual(
                            (
                                await session.properties_read(DEVICE, "last_frame_id")
                            ).observation.value,
                            first["frame_id"],
                        )
                        third = await snap(target, "frame-03")
                        self.assertNotEqual(first["stream_epoch"], third["stream_epoch"])
                        self.assertEqual(
                            (
                                await session.properties_read(DEVICE, "last_frame_id")
                            ).observation.value,
                            third["frame_id"],
                        )
                        self.assertEqual(len(list((self.root / "frames").glob("*/sensor.raw"))), 2)
                finally:
                    await listener.close()
                    await server.close()
            with self.camera() as restarted_owner:
                restarted = build_server(restarted_owner)
                listener = await restarted.listen(target)
                try:
                    self.assertEqual(await snap(target, "frame-01"), first)
                    self.assertEqual(self.sdk.opens[-1].pulls, 0)
                finally:
                    await listener.close()
                    await restarted.close()

        asyncio.run(exercise())

    def test_manual_trial_rejects_stale_frames_and_witnesses_restored_default(self):
        baseline, desired = 9876, 19876

        def row(n, exp):
            return (n, n * 1000, 15, n, exp)

        self.sdk.scripts.extend(
            [
                [row(n, baseline) for n in (1, 2)],
                [
                    row(n, t)
                    for n, t in enumerate(
                        (baseline, baseline, desired, baseline, desired, desired), 3
                    )
                ],
                [
                    row(n, t)
                    for n, t in enumerate((desired, baseline, desired, baseline, baseline), 9)
                ],
                [row(n, t) for n, t in enumerate((desired, baseline, baseline), 14)],
            ]
        )
        with self.camera() as owner:
            frame = owner.capture_at_exposure("op-trial", 20000)
            fixed = owner.capture("op-next")
        self.assertEqual((frame["sequence"], fixed["sequence"]), (8, 16))
        self.assertEqual(frame["exposure_us"], desired)
        self.assertEqual(frame["restored_exposure_us"], baseline)
        self.assertEqual(frame["default_exposure_us"], 10000)
        self.assertEqual(
            (frame["requested_exposure_us"], frame["configured_exposure_us"]), (20000, 20000)
        )
        self.assertEqual(frame["exposure_source"], "frame_info")
        self.assertEqual(self.sdk.opens[0].exposure_writes, [10000, 20000, 10000])
        meta = json.loads((self.root / frame["metadata"]).read_text())
        self.assertTrue(all(meta[k] == v for k, v in frame.items()))
        checkpoints = meta["exposure_trial"]
        self.assertEqual(
            [checkpoints[k]["barrier_sequence"] for k in ("initial", "requested", "restored")],
            [1, 7, 12],
        )
        self.assertEqual(
            [checkpoints[k]["sequence"] for k in ("initial", "requested", "restored")], [2, 8, 13]
        )
        self.assertEqual(
            [checkpoints[k]["discarded_frames"] for k in ("initial", "requested", "restored")],
            [1, 5, 4],
        )
        self.assertEqual((self.root / frame["raw"]).read_bytes(), struct.pack("=6H", *range(8, 14)))

    def test_trial_fails_closed_on_missing_exposure_and_restoration_fault(self):
        # In the first stream no flagged default integration is available. In the
        # second stream the captured trial cannot be certified as restored.
        self.sdk.scripts.extend(
            [
                [(1, 10, 3, 1)],
                [(1, 10, 15, 1), (2, 20, 15, 2)],
                [(3, 30, 15, 3), (4, 40, 15, 4)],
                [(5, 50, 15, 5, 19876), (6, 60, 15, 6, 19876)],
                [(1, 10, 15, 1), (2, 20, 3, 2)],
            ]
        )
        with self.camera(timeout_s=0.07) as owner:
            with self.assertRaisesRegex(CameraError, "Per-frame"):
                owner.capture_at_exposure("op-no-flags", 20000)
            self.assertEqual(self.sdk.opens[-1].exposure_writes, [10000])
            with self.assertRaisesRegex(CameraError, "restoration"):
                owner.capture_at_exposure("op-stuck", 20000)
            self.assertEqual(owner.connection, "disconnected")
            self.assertEqual(self.sdk.opens[-1].exposure_writes, [10000, 20000, 10000])
            self.assertFalse((self.root / "frames").exists())
            fixed = owner.capture("op-clean")
            self.assertEqual(len(self.sdk.opens), 3)
            self.assertEqual(
                (fixed["exposure_us"], fixed["exposure_source"]), (10000, "configured_readback")
            )

    def test_manual_request_range_alias_and_missing_metadata_during_trial(self):
        with self.camera(timeout_s=0.05) as owner:
            for bad in (True, 5.5, 25, 500001):
                with self.assertRaises(CameraError):
                    owner.capture_at_exposure("op-range", bad)
            self.sdk.scripts.extend(
                [
                    [(1, 10, 15, 1), (2, 20, 15, 2)],
                    [(3, 30, 3, 3)],
                    [(4, 40, 15, 4), (5, 50, 15, 5)],
                ]
            )
            with self.assertRaisesRegex(CameraError, "Per-frame"):
                owner.capture_at_exposure("op-lost-flag", 17000)
            self.assertEqual(self.sdk.opens[-1].exposure_writes, [10000, 17000, 10000])
            self.assertFalse((self.root / "frames").exists())
        self.sdk.scripts.extend(
            [
                [(1, 10, 15, 1), (2, 20, 15, 2)],
                [(3, 30, 15, 3), (4, 40, 15, 4)],
                [(5, 50, 15, 5), (6, 60, 15, 6)],
            ]
        )
        with self.camera(timeout_s=0.05, exposure_us=70) as owner:
            # The double represents both short requests by the same realized exposure.
            with self.assertRaisesRegex(CameraError, "Timed out"):
                owner.capture_at_exposure("op-aliased", 75)
            self.assertEqual(self.sdk.opens[-1].exposure_writes, [70, 75, 70])
            self.assertFalse((self.root / "frames").exists())

    def test_wrong_direction_quantization_and_failed_setter_cannot_publish(self):
        normal = [(n, n * 10, 15, n) for n in (1, 2)]
        attempt = [(n, n * 10, 15, n) for n in (3, 4)]
        restore = [(n, n * 10, 15, n) for n in (5, 6)]
        self.sdk.scripts.extend([normal, attempt, restore, normal, restore])
        with self.camera(timeout_s=0.05) as owner:
            handle = owner.handle
            handle.get_RealExpoTime = lambda: 9800 if handle.exposure == 20000 else 9876
            with self.assertRaisesRegex(CameraError, "Timed out"):
                owner.capture_at_exposure("op-backwards", 20000)
            self.assertEqual(handle.exposure_writes, [10000, 20000, 10000])
            self.assertFalse((self.root / "frames").exists())
        with self.camera(timeout_s=0.15) as owner:
            handle = owner.handle
            original = handle.put_ExpoTime

            def interrupted_write(t):
                original(t)
                if t == 20000:
                    raise HResult(0x8007001F)

            handle.put_ExpoTime = interrupted_write
            with self.assertRaisesRegex(CameraError, "SDK exposure trial failed"):
                owner.capture_at_exposure("op-partial-write", 20000)
            self.assertEqual(handle.exposure_writes, [10000, 20000, 10000])
            self.assertFalse((self.root / "frames").exists())

    @unittest.skipIf(os.name == "nt", "Unix socket strict integration fixture")
    def test_strict_manual_action_replay_and_live_cancellation(self):
        self.sdk.scripts.extend(
            [
                [(n, n * 100, 15, n) for n in pair]
                for pair in ((1, 2), (3, 4), (5, 6), (7, 8), (), (9, 10))
            ]
        )

        async def exercise():
            with self.camera() as owner:
                target = "unix:" + str(self.root / "camera.sock")
                server = build_server(owner)
                listener = await server.listen(target)
                try:
                    async with await Client.connect(target, strict=True) as client:
                        limits = (
                            await client.properties_read(DEVICE, "exposure_limits", fresh=True)
                        ).observation
                        self.assertEqual(
                            limits.value, dict(min_us=50, max_us=500000, default_us=10000)
                        )

                        async def run(key, wait):
                            return (
                                await client.actions_invoke(
                                    DEVICE,
                                    "capture_at_exposure",
                                    {"exposure_us": 20000},
                                    operation_key=key,
                                    wait_ms=wait,
                                )
                            ).operation

                        first = await run("camera-one", 3000)
                        self.assertEqual(first.state, "completed", first.error)
                        duplicate = await run("camera-one", 3000)
                        self.assertEqual(first.result, duplicate.result)
                        self.assertEqual(owner.handle.pulls, 6)
                        pending = await run("camera-cancel", 0)
                        for _ in range(100):
                            if owner.handle.flushed == 5:
                                break
                            await asyncio.sleep(0.005)
                        self.assertEqual(owner.handle.flushed, 5)
                        await client.operations_cancel(pending.operation_id)
                        settled = (
                            await client.operations_wait(pending.operation_id, 3000)
                        ).operation
                        self.assertEqual(settled.state, "canceled", settled.error)
                        self.assertEqual(owner.handle.get_ExpoTime(), 10000)
                        self.assertEqual(owner.last_frame_id, first.result["frame_id"])
                        self.assertEqual(len(list((self.root / "frames").glob("*/sensor.raw"))), 1)
                finally:
                    await listener.close()
                    await server.close()

        asyncio.run(exercise())

    @unittest.skipUnless(os.environ.get("TRIACT_TOUPCAM_SDK"), "Optional installed ToupCam SDK")
    def test_first_party_wrapper_callback_and_v4_buffer_without_camera(self):
        # Only the ABI version query enters the official native library. Interpose memory-only
        # callback/pull functions before constructing a handle; never enumerate or open USB.
        sdk = load_sdk(os.environ["TRIACT_TOUPCAM_SDK"])
        api = sdk.Toupcam
        self.assertTrue(api.Version())
        native = api._Toupcam__lib
        self.addCleanup(setattr, api, "_Toupcam__lib", native)
        sdk_calls = []
        raw = bytes.fromhex("3412 bc0a")

        def start(handle, callback, context):
            callback(sdk.TOUPCAM_EVENT_IMAGE, context.value)

        def pull(handle, buf, still, bits, pitch, info):
            self.assertEqual((still, bits, pitch), (0, 0, -1))
            native.Toupcam_PullImageV4.argtypes[1].from_param(buf)
            ctypes.memmove(buf, raw, len(raw))
            v3 = info._obj.v3
            v3.width, v3.height, v3.flag, v3.seq, v3.timestamp = 2, 1, 7, 91, 60123
            v3.expotime = programmed[0] - 6

        programmed = [10000]

        def exp_range(handle, low, high, default):
            low._obj.value, high._obj.value, default._obj.value = 60, 500000, 10000

        api._Toupcam__lib = SimpleNamespace(
            Toupcam_get_ExpTimeRange=exp_range,
            Toupcam_put_ExpoTime=lambda h, n: programmed.__setitem__(0, n.value),
            Toupcam_get_ExpoTime=lambda h, n: setattr(n._obj, "value", programmed[0]),
            Toupcam_get_RealExpoTime=lambda h, n: setattr(n._obj, "value", programmed[0] - 6),
            Toupcam_StartPullModeWithCallback=start,
            Toupcam_PullImageV4=pull,
            Toupcam_Stop=lambda _: sdk_calls.append("stop"),
            Toupcam_Close=lambda _: sdk_calls.append("close"),
        )
        with api(1) as cam:
            # Exercise the official Python wrapper and its actual ctypes callback trampoline,
            # frame-info conversion and native pointer contract with an in-memory handle.
            cam.StartPullModeWithCallback(lambda evt, ctx: ctx.append(evt), sdk_calls)
            self.assertEqual(cam.get_ExpTimeRange(), (60, 500000, 10000))
            cam.put_ExpoTime(21371)
            self.assertEqual((cam.get_ExpoTime(), cam.get_RealExpoTime()), (21371, 21365))
            info = sdk.ToupcamFrameInfoV4()
            buf = ctypes.create_string_buffer(len(raw))
            cam.PullImageV4(buf, 0, 0, -1, info)
            cam.Stop()
        self.assertEqual(buf.raw, raw)
        self.assertEqual(
            (info.v3.width, info.v3.height, info.v3.seq, info.v3.timestamp), (2, 1, 91, 60123)
        )
        self.assertTrue(info.v3.flag & sdk.TOUPCAM_FRAMEINFO_FLAG_EXPOTIME)
        self.assertEqual(info.v3.expotime, 21365)
        self.assertEqual(sdk_calls, [sdk.TOUPCAM_EVENT_IMAGE, "stop", "close"])


if __name__ == "__main__":
    unittest.main()
