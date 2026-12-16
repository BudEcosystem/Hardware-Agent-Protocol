"""Focus routines with a real OR1 BHMS service and a committed, off-nominal dry seat."""

from contextlib import AsyncExitStack
import json
from pathlib import Path
import tempfile
import time
import unittest

from . import camera_focus, focus_home
from . import objective_registration as reg
from .test_camera_focus import CameraJob
from .test_focus_home import Bench
from .test_objective_registration import BOOT, UID, served


class FocusAfterSeek(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = await AsyncExitStack().__aenter__()
        self.addAsyncCleanup(self.stack.aclose)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.lens = "10x"
        self.plant, address = await served(self.stack, self.root, lambda: self.lens)
        self.conn = await reg.connect(self.stack, address, UID, "fixture")

    async def attach_reader(self, device, *, position=23, committed=23, radius=3):
        axis = {"settings": {"10": 22, "40": 37}}
        if radius is not None:
            axis["seek_radius_pulses"] = radius
        device.axes["AX05"] = axis
        device.sp["AX05"]["absolute_pulses"] = position
        witness = await reg.sample(self.conn, UID, "fixture")
        path = self.root / "seated.json"
        path.write_text(
            json.dumps(
                dict(
                    registration="test",
                    status="seated",
                    landing_pulses=committed,
                    witness=reg.cursor(witness),
                )
            )
        )
        record = dict(
            axis=axis,
            barrels={"10": {}, "40": {}},
            uid=UID,
            boot=BOOT,
            source="fixture",
            registered_utc=time.time() - 1,
            expires_utc=time.time() + 60,
        )
        joint = reg.ObjectiveSeat(
            dict(record=record, digest="test", state=path), self.conn
        )
        self.stack.callback(joint.lock.close)
        device.objective_reader = joint
        device.seated_objective = joint.check
        return joint, witness

    async def test_home_keeps_actual_coordinate_pinned(self):
        d = Bench(self.root)
        joint, before = await self.attach_reader(d)
        receipt = await focus_home.home_focus(d, key="offset")
        self.assertEqual(receipt["status"], "referenced")
        self.assertEqual(receipt["initial_spindles"]["AX05"]["absolute_pulses"], 23)
        self.assertGreater(joint.state["witness"]["seq"], before["seq"] + 1)
        self.assertEqual(joint.state["landing_pulses"], 23)

    async def test_autofocus_selects_matching_profile_and_keeps_actual_pose(self):
        job = CameraJob(self.root)
        first = job.device.conf["camera_focus"]
        other = dict(first, qualification_id="40x-window", dry_objective=40)
        job.device.conf["camera_focus"] = [other, first]
        joint, before = await self.attach_reader(job.device)
        receipt = await camera_focus.autofocus(job, key="offset")
        self.assertEqual(receipt["status"], "focused")
        self.assertEqual(receipt["qualification_id"], first["qualification_id"])
        self.assertEqual(receipt["initial_spindles"]["AX05"]["absolute_pulses"], 23)
        self.assertGreaterEqual(joint.state["witness"]["seq"], before["seq"] + 2)

    async def test_other_position_inside_search_band_cannot_rehome(self):
        device = Bench(self.root)
        await self.attach_reader(device, position=22, committed=23)
        with self.assertRaisesRegex(focus_home.HomeFault, "commissioned AX05 position"):
            await focus_home.home_focus(device, key="displaced")
        self.assertFalse(device.pulsed)

    async def test_unseated_barrel_blocks_camera_focus_at_nominal(self):
        job = CameraJob(self.root)
        await self.attach_reader(job.device, position=22, committed=22)
        self.lens = None
        with self.assertRaisesRegex(camera_focus.AutofocusFault, "quarantin"):
            await camera_focus.autofocus(job, key="lost-optics")
        self.assertFalse(job.device.move_order)
        self.assertEqual(job.n, 0)

    async def test_legacy_registration_keeps_exact_detent(self):
        d = Bench(self.root)
        joint, _ = await self.attach_reader(d, radius=None)
        with self.assertRaisesRegex(focus_home.HomeFault, "commissioned AX05 position"):
            await focus_home.home_focus(d, key="legacy")
        self.assertEqual(joint.state["status"], "quarantined")
        self.assertFalse(d.pulsed)

    async def test_outside_qualified_band_even_with_saved_landing(self):
        d = Bench(self.root)
        await self.attach_reader(d, position=26, committed=26)
        with self.assertRaisesRegex(focus_home.HomeFault, "commissioned AX05 position"):
            await focus_home.home_focus(d, key="outside")
        self.assertFalse(d.pulsed)
