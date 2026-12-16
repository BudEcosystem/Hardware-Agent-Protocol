"""Dry ruled-target fixture; no camera, microscope or biological material required."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np

from . import camera_focus as af
from .test_focus_home import Bench
from triAct.loader.endpoint import SENSOR


class Stand(Bench):
    def __init__(self, root):
        super().__init__(root)
        base = self.sp["AX01"].copy()
        self.axes = {f"AX{i:02}": {} for i in range(1, 10)}
        self.axes["AX05"]["settings"] = {"10": 22, "40": 37}
        self.axes["AX08"]["settings"] = {"camera": 100, "ocular": 80}
        self.sp = {
            a: dict(base, axis=a, uid=f"{i:024x}", absolute_pulses=22 if a == "AX05" else 100)
            for i, a in enumerate(self.axes, 1)
        }
        self.conf.update(
            camera_id="ccd-A",
            camera_serial="serial-A",
            camera_focus=dict(
                qualification_id="sector-A",
                dry_objective=10,
                coarse_axis_position=100,
                xy_window_pulses=[[85, 115], [90, 120]],
                focus_window_pulses=[70, 110],
                step_pulses=10,
                max_path_mm=0.40,
                max_mm_per_pulse=0.002,
                stop_allowance_mm=0.0001,
                encoder_sign=-1,
                settle_ms=0,
                slide_ids=["ruling", "crosshatch"],
            ),
        )
        self.inv["stage"] = "ruling"
        self.inv["sensors"] ^= (1 << SENSOR.index("stage_glass")) | (
            1 << SENSOR.index("stage_empty")
        )
        self.camera_reserved = False
        self.move_order = []

    @asynccontextmanager
    async def held_homing_leases(self, include_camera=False):
        if not include_camera or self.camera_reserved:
            raise RuntimeError("Camera reservation unavailable")
        async with super().held_homing_leases():
            self.camera_reserved = True
            try:
                yield
            finally:
                self.camera_reserved = False

    async def move(self, axis, *, pulses, key, home_check):
        self.move_order.append(pulses)
        assert self.camera_reserved and self.lease and axis == "AX01"
        state = self.sp[axis]
        op = await self.observe_focus()
        home_check(dict(state), op)
        if self.failure == "refused":
            raise af.HomeRefused("Gateway refused motion")
        self.active = 1
        initial = state["encoder_edges"]
        state["absolute_pulses"] += pulses
        state["encoder_edges"] = 50 - round((state["absolute_pulses"] - 100) * 17 / 75)
        if self.failure == "wrong_sign":
            state["encoder_edges"] = initial + (1 if pulses > 0 else -1)
        if self.failure == "lost":
            raise ConnectionError("Terminal reply lost")
        if self.failure == "cancel_after_dispatch":
            self.cancelled = True
            await asyncio.sleep(0.3)
        self.active = 0
        result = dict(
            hub_port=axis,
            motor_permit=False,
            vm_off_mv=5,
            encoder_edges=state["encoder_edges"],
            absolute_pulses=state["absolute_pulses"],
            delta_edges=initial - state["encoder_edges"],
        )
        return dict(
            id=key, pod_axis=axis, arguments=dict(pulses=pulses), result=result, focus_before=op
        )


class CameraJob:
    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        self.dir = folder
        self.device = Stand(folder)
        self.cancel = self.device.cancel
        self.events = []
        self.n = 0
        self.fault = ""
        self.optimum = 90
        self.fourcc = "RGGB"

    def event(self, kind, message, **fields):
        self.events.append(dict(kind=kind, message=message, **fields))

    async def capture(self, reason, *, key):
        self.n += 1
        n = self.n
        d = self.device
        assert d.camera_reserved and d.lease
        at = d.sp["AX01"]["absolute_pulses"]
        # Defocus reduces modulation at the constant object frequency (synthetic dry ruling).
        sigma = 0.65 + abs(at - self.optimum) * 0.22
        if self.fault == "repeat_mismatch" and n == 7:
            sigma = 4.0
        amplitude = 1250 * np.exp(-0.5 * (2 * np.pi * sigma / 20) ** 2)
        x = np.arange(96)
        field = np.tile(2100 + amplitude * np.sin(2 * np.pi * x / 20), (96, 1))
        if self.fourcc != "YYYY":
            field *= np.tile([[0.9, 1.0], [1.0, 1.1]], (48, 48))
        if self.fault == "clipped":
            field[:] = 4095
        if self.fault == "blank":
            field[:] = 1830
        if self.fault == "lamp" and n == 3:
            field *= 0.80
        data = field.astype(np.uint16)
        path = Path(f"sensor-{n}.npy")
        np.save(self.dir / path, data, allow_pickle=False)
        stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        meta = dict(
            camera_id="ccd-A",
            serial="serial-A",
            operation_id=key,
            stream_epoch="stream-x",
            height=96,
            width=96,
            valid_bits=12,
            storage_bits=16,
            row_padding_bytes=0,
            row_order="SDK upside_down=0",
            valid_bit_alignment="lsb",
            resolution_index=0,
            sdk_pixel_format=2,
            fourcc=self.fourcc,
            byte_order="little",
            gain_pct=100,
            gain_source="frame_info",
            exposure_us=5000,
            configured_exposure_us=5000,
            requested_exposure_us=5000,
            exposure_source="frame_info",
            frame_id=f"{n:032x}",
            sha256=hashlib.sha256(data.tobytes()).hexdigest(),
            request_utc=stamp,
            pull_utc=stamp,
            sequence=2 * n,
            device_timestamp_us=2 * n * 100,
            barrier_sequence=2 * n - 1,
            barrier_device_timestamp_us=(2 * n - 1) * 100,
        )
        if self.fault == "sha":
            meta["sha256"] = "a" * 64
        if self.fault == "dimensions":
            meta["height"] -= 1
        if self.fault == "time":
            meta["request_utc"] = datetime.fromtimestamp(
                time.time() - 3600, timezone.utc
            ).isoformat()
        if n == 3:
            if self.fault == "duplicate":
                meta["frame_id"] = f"{1:032x}"
            if self.fault == "nonmonotonic":
                meta["sequence"] = meta["barrier_sequence"]
            if self.fault == "stream":
                meta["stream_epoch"] = "stream-y"
            if self.fault == "exposure":
                meta["exposure_us"] *= 2
            if self.fault == "hand_turn":
                d.sp["AX03"]["encoder_edges"] += 1
            if self.fault == "loader":
                d.inv["stage"] = ""
            if self.fault == "lease_expired":
                d.lost = True
        return dict(sensor=meta, raw_frame=path.as_posix(), frame=f"{n}.png")


class CameraAutofocus(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    async def test_pixels_pin_the_interior_peak_on_both_scan_directions(self):
        for i, (start, target, slide, fmt) in enumerate(
            ((100, 90, "ruling", "RGGB"), (78, 100, "crosshatch", "YYYY"))
        ):
            j = CameraJob(self.root / str(i))
            j.device.sp["AX01"].update(
                absolute_pulses=start, encoder_edges=50 - round((start - 100) * 17 / 75)
            )
            j.optimum = target
            j.device.inv["stage"] = slide
            j.fourcc = fmt
            r = await af.autofocus(j, key="seek")
            self.assertEqual(r["status"], "focused")
            self.assertEqual(r["best_position_pulses"], target)
            self.assertEqual(len(r["samples"]), 8)
            self.assertEqual(len({q["operation_id"] for q in r["samples"]}), 8)
            self.assertEqual(r["slide_id"], slide)
            self.assertLess(r["qualified_path_bound_mm"], 0.4)
            self.assertEqual(
                r["uncertainty"]["neighbor_bracket_pulses"], [target - 10, target + 10]
            )
            self.assertEqual(len(r["repeat_frames"]), 2)
            self.assertFalse(j.device.lease or j.device.camera_reserved)
            scores = [q for q in r["samples"] if q["phase"] == "scan"]
            self.assertEqual(max(scores, key=lambda q: q["score"])["position_pulses"], target)
            self.assertEqual(len([q for q in j.events if q["kind"] == "observation"]), 8)
            self.assertTrue(all(m["receipt"]["vm_off_mv"] < 1000 for m in r["moves"]))
            before = list(j.device.move_order)
            with self.assertRaisesRegex(af.AutofocusFault, "already journaled"):
                await af.autofocus(j, key="seek")
            self.assertEqual(j.device.move_order, before)

    async def test_camera_evidence_and_repeated_peak_failures(self):
        for case in (
            "blank",
            "clipped",
            "dimensions",
            "sha",
            "time",
            "duplicate",
            "nonmonotonic",
            "stream",
            "exposure",
            "lamp",
            "repeat_mismatch",
            "hand_turn",
            "loader",
            "lease_expired",
            "boundary",
        ):
            with self.subTest(case=case):
                j = CameraJob(self.root / case)
                j.fault = case
                if case == "boundary":
                    j.optimum = 110
                with self.assertRaises(af.AutofocusFault) as cm:
                    await af.autofocus(j, key="seek")
                self.assertEqual(cm.exception.receipt["status"], "not_focused")
                self.assertNotIn("best_position_pulses", cm.exception.receipt)
                self.assertFalse(j.device.lease or j.device.camera_reserved)
                if case in ("blank", "clipped", "dimensions", "sha", "time"):
                    self.assertEqual(j.device.move_order, [])

    async def test_unknown_motor_outcome_stops_without_reposition_or_replay(self):
        for case in ("lost", "wrong_sign", "cancel_after_dispatch", "refused"):
            j = CameraJob(self.root / case)
            j.device.failure = case
            with self.assertRaises(af.AutofocusFault) as cm:
                await af.autofocus(j, key="seek")
            self.assertEqual(len(j.device.move_order), 1)
            if case == "refused":
                self.assertEqual(cm.exception.receipt["status"], "not_focused")
                self.assertEqual(j.device.stop_calls, [])
            else:
                self.assertEqual(cm.exception.receipt["status"], "indeterminate")
                self.assertEqual(j.device.stop_calls, ["AX01"])
                self.assertTrue(cm.exception.receipt["moves"][-1]["rail_off_verified"])
                with self.assertRaisesRegex(af.AutofocusFault, "independent recommissioning"):
                    await af.autofocus(j, key="new")
                self.assertEqual(len(j.device.move_order), 1)

    async def test_existing_second_slide_profile_cannot_clear_unknown_motion(self):
        j = CameraJob(self.root)
        first = j.device.conf["camera_focus"] | {"slide_ids": ["ruling"]}
        second = first | {"qualification_id": "sector-B", "slide_ids": ["crosshatch"]}
        j.device.conf["camera_focus"] = [first, second]
        j.device.failure = "lost"
        with self.assertRaises(af.AutofocusFault):
            await af.autofocus(j, key="first")
        j.device.failure = None
        j.device.inv["stage"] = "crosshatch"
        with self.assertRaisesRegex(af.AutofocusFault, "recommissioning"):
            await af.autofocus(j, key="second", config=second)
        with self.assertRaisesRegex(ValueError, "absent"):
            await af.autofocus(
                j, key="unregistered", config=second | {"qualification_id": "uninstalled"}
            )
        self.assertEqual(len(j.device.move_order), 1)

    async def test_clearance_and_reservations_before_first_scan(self):
        for case in (
            "oil",
            "wrong_slide",
            "wrong_objective",
            "blocked_beam",
            "coarse",
            "xy",
            "budget",
            "bounds",
            "busy",
        ):
            j = CameraJob(self.root / case)
            d = j.device
            if case == "oil":
                d.conf["camera_focus"]["dry_objective"] = 100
            elif case == "wrong_slide":
                d.inv["stage"] = "unregistered"
            elif case == "wrong_objective":
                d.sp["AX05"]["absolute_pulses"] = 37
            elif case == "blocked_beam":
                d.sp["AX08"]["absolute_pulses"] = 80
            elif case == "coarse":
                d.sp["AX02"]["absolute_pulses"] += 1
            elif case == "xy":
                d.sp["AX03"]["absolute_pulses"] = 200
            elif case == "budget":
                d.conf["camera_focus"]["max_path_mm"] = 0.03
            elif case == "bounds":
                d.sp["AX01"]["lower"] = 80
            elif case == "busy":
                d.camera_reserved = True
            with self.subTest(case=case), self.assertRaises((af.AutofocusFault, ValueError)):
                await af.autofocus(j, key="seek")
            self.assertEqual(j.n, 0)
            self.assertFalse(d.move_order)


if __name__ == "__main__":
    unittest.main()
