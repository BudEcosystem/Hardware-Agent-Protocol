"""BHMS SDK → Unix socket → real framed POSIX PTY → compiled C pod endpoint.

Run from the repository root with `python3 -m unittest triAct.firmware.test_gateway`.
The native process models spindle motion. Its reports are labeled simulated.
"""

import asyncio
import dataclasses
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from bhms.client import Client
from triAct.firmware.gateway import Commission, device_server
from triAct.firmware.link import Op, PodLink, Request

HERE = Path(__file__).resolve().parent
DEVICE = "triact-ax01"
UID = "0123456789abcdef13579bdf"


class GatewayTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        subprocess.run(
            ["make", "-C", str(HERE), "BUILD=" + cls.build.name, "all"],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        cls.native = Path(cls.build.name) / "pod-emulator"

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        master, slave = os.openpty()
        try:
            self.port = PodLink(os.ttyname(slave), timeout=0.15)
            self.proc = subprocess.Popen([self.native], stdin=master, stdout=master)
        finally:
            os.close(slave)
            os.close(master)
        self.addCleanup(self.proc.wait, 2)
        self.addCleanup(self.proc.terminate)
        self.addCleanup(self.port.close)
        self.profile = Commission("AX01", UID, 1, 0, 0, 0, 0, -100, 100, 1, 5, 100)
        self.active = False
        self.addAsyncCleanup(self.disconnect)
        await self.connect()

    async def connect(self):
        self.srv, self.axis = device_server(
            self.port, self.profile, self.path / "state", simulated=True
        )
        uri = "unix:" + str(self.path / "axis.sock")
        self.listener = await self.srv.listen(uri)
        self.client = await Client.connect(uri)
        self.active = True
        self.lease = (await self.client.leases_acquire([DEVICE], 12000)).lease.lease_id

    async def disconnect(self):
        if self.active:
            await self.client.close()
            await self.listener.close()
            await self.srv.close()
            self.active = False

    async def invoke(self, count, key, wait=2000):
        return await self.client.actions_invoke(
            DEVICE,
            "move_relative",
            {"pulses": count},
            operation_key=key,
            lease_id=self.lease,
            wait_ms=wait,
        )

    async def finish(self, identifier):
        for _ in range(150):
            res = (await self.client.operations_get(identifier)).operation
            if res.state in {"completed", "canceled", "failed", "unknown"}:
                return res
            await asyncio.sleep(0.015)
        self.fail("Operation did not settle")

    async def wait_for_steps(self):
        for _ in range(60):
            r = await asyncio.to_thread(self.port.read)
            if r.permit and abs(r.position) >= 4:
                return r
            await asyncio.sleep(0.01)
        self.fail("Native firmware never emitted the expected pulses")

    async def test_bounds_measurement_and_durable_no_replay(self):
        self.assertTrue(self.client.server.capabilities.operations.durable)
        first = (await self.invoke(75, "one")).operation
        self.assertEqual(first.state, "completed", first)
        self.assertEqual(
            first.result,
            {
                "absolute_pulses": 75,
                "encoder_edges": 17,
                "delta_edges": 17,
                "motor_permit": False,
            },
        )
        self.assertEqual(
            first.effect, "unverified"
        )  # Explicitly simulated bench plant.
        denied = (await self.invoke(30, "exceeds-original")).operation
        self.assertEqual(denied.state, "failed")
        self.assertFalse(self.port.read().permit)
        self.assertEqual(self.port.read().owner, 1)
        second = (await self.invoke(-50, "return")).operation
        self.assertEqual(second.state, "completed", second)
        self.assertEqual(second.result["absolute_pulses"], 25)
        self.assertEqual(self.port.read().owner, 2)
        await self.disconnect()
        await self.connect()
        dup = await self.invoke(75, "one")
        self.assertTrue(dup.replayed)
        self.assertEqual(dup.operation.operation_id, first.operation_id)
        fresh = (await self.invoke(5, "unwitnessed-restart")).operation
        self.assertEqual(fresh.state, "failed")
        self.assertEqual(self.port.read().owner, 2)
        self.assertEqual(second.result["encoder_edges"], 6)
        self.assertEqual(self.port.read().encoder, second.result["encoder_edges"])

    async def test_cancel_sends_wire_stop_and_invalidates_window(self):
        operation = (await self.invoke(95, "cancel", wait=0)).operation
        await self.wait_for_steps()
        await self.client.operations_cancel(
            operation.operation_id, reason="stop during motion"
        )
        result = await self.finish(operation.operation_id)
        self.assertEqual(result.state, "canceled", result)
        r = self.port.read()
        self.assertFalse(r.permit)
        self.assertTrue(0 < r.position < 95)
        blocked = (await self.invoke(20, "after-cancel")).operation
        self.assertEqual(blocked.state, "failed")
        self.assertEqual(self.port.read().owner, r.owner)

    async def test_independent_stop_reaches_active_firmware(self):
        operation = (await self.invoke(100, "stop", wait=0)).operation
        await self.wait_for_steps()
        await self.client.stop("physical stop", device_ids=[DEVICE])
        await self.finish(operation.operation_id)
        for _ in range(25):
            if not self.port.read().permit:
                break
            await asyncio.sleep(0.01)
        r = self.port.read()
        self.assertFalse(r.permit)
        self.assertLess(r.position, 100)
        await asyncio.sleep(0.04)
        self.assertEqual(self.port.read().position, r.position)
        self.assertFalse(self.axis.valid)

    async def test_unknown_after_real_move_lost_ack_is_never_replayed(self):
        exchange = self.port.exchange
        moves = []

        def drop_receipt(request):
            answer = exchange(request)
            if request.op == Op.MOVE:
                moves.append(request)
                time.sleep(0.06)
                raise TimeoutError(
                    "Injected lost ACK after native endpoint accepted MOVE"
                )
            return answer

        self.port.exchange = drop_receipt
        result = (await self.invoke(65, "lost")).operation
        self.assertEqual(result.state, "unknown", result)
        stopped = self.port.read()
        self.assertFalse(stopped.permit)
        self.assertTrue(0 < stopped.position < 65)
        dup = await self.invoke(65, "lost")
        self.assertTrue(dup.replayed)
        self.assertEqual(dup.operation.state, "unknown")
        self.assertEqual(len(moves), 1)

    async def test_wrong_uid_boot_encoder_or_owner_refused_on_wire(self):
        await self.disconnect()
        for item, value in (
            ("uid", "0" * 24),
            ("boot", 2),
            ("encoder", 1),
            ("invalid_edges", 1),
            ("owner", 1),
        ):
            with self.subTest(field=item):
                self.profile = dataclasses.replace(self.profile, **{item: value})
                await self.connect()
                result = (await self.invoke(10, "wrong-" + item)).operation
                self.assertEqual(result.state, "failed", result)
                self.assertFalse(self.port.read().permit)
                self.assertEqual(self.port.read().owner, 0)
                await self.disconnect()
                self.profile = dataclasses.replace(
                    self.profile, **{item: {"uid": UID, "boot": 1}.get(item, 0)}
                )

    async def test_single_pulse_trim_then_observable_move(self):
        trim = (
            await self.client.actions_invoke(
                DEVICE,
                "trim_relative",
                {"pulses": 1},
                operation_key="trim",
                lease_id=self.lease,
                wait_ms=2000,
            )
        ).operation
        self.assertEqual(trim.state, "completed", trim)
        self.assertEqual(trim.effect, "unverified")
        self.assertEqual(
            trim.result,
            {
                "absolute_pulses": 1,
                "encoder_edges": 0,
                "delta_edges": 0,
                "motor_permit": False,
            },
        )
        moved = (await self.invoke(75, "full")).operation
        self.assertEqual(moved.state, "completed", moved)
        self.assertEqual(moved.result["absolute_pulses"], 76)
        self.assertEqual(moved.result["encoder_edges"], 17)
        self.assertFalse(self.port.read().permit)

    async def test_long_move_renews_native_lease_and_sdk_loss_stops(self):
        await self.disconnect()
        self.profile = dataclasses.replace(self.profile, period_ms=16)
        await self.connect()
        moved = (await self.invoke(75, "renew")).operation
        self.assertEqual(moved.state, "completed", moved)
        r = self.port.read()
        self.assertGreater(r.sequence, r.move_sequence)
        pending = (await self.invoke(-90, "lose-bhms-lease", wait=0)).operation
        await self.wait_for_steps()
        await self.client.leases_release(self.lease)
        result = await self.finish(pending.operation_id)
        self.assertEqual(result.state, "canceled", result)
        self.assertFalse(self.port.read().permit)

    async def test_outside_claim_and_measured_manual_drift_refused(self):
        first = (await self.invoke(15, "initial")).operation
        self.assertEqual(first.state, "completed", first)
        read = self.port.read

        def manual():
            # Inject an independent manual encoder tick into an otherwise
            # authentic native READ response. No motion command may follow.
            return dataclasses.replace(read(), encoder=4)

        self.port.read = manual
        result = (await self.invoke(15, "manual-drift")).operation
        self.assertEqual(result.state, "failed")
        self.assertEqual(read().owner, 1)
        self.port.read = read
        await self.disconnect()
        self.profile = dataclasses.replace(
            self.profile, owner=1, position=15, encoder=3
        )
        await self.connect()
        self.port.exchange(Request(Op.CLAIM, 1, 1, 123, 1000))
        result = (await self.invoke(5, "foreign-owner")).operation
        self.assertEqual(result.state, "failed")
        self.assertEqual(read().owner, 2)
        self.assertFalse(read().permit)


if __name__ == "__main__":
    unittest.main()
