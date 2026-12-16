"""Two strict Unix BHMS servers: native C reader on a PTY and a separately sequenced gauge fixture."""

import asyncio
from contextlib import AsyncExitStack
import hashlib
from importlib import import_module
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

from bhms.server import DeviceServer, Range, Reading

from .focus_park import load_survey
from .park_survey import acquire

SENSOR = import_module("triAct.firmware.focus-sensor.test_sensor")


class SurveyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # The two fixture services must meet the reader's physical 120 ms validity window.
        # Exercise their normal production event-loop settings during this timing test.
        asyncio.get_running_loop().set_debug(False)
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.out = self.temp / "qualification.json"
        self.z = -6.5
        self.direction = "rising"
        self.seq = self.reads = 0
        self.epoch = "gauge-power-cycle-4"
        self.fault = ""
        self.gauge_source = "fixture"

        def station():
            low, high = (-3.45, -2.15) if self.direction == "rising" else (-3.55, -2.25)
            return 0.25, low <= self.z <= high

        self.rack = SENSOR.Rack(SENSOR.build_wire(self.temp), station)
        self.stack.callback(self.rack.close)
        now = time.time()
        cal = SENSOR.W.Calibration(
            SENSOR.UID,
            "scope-1",
            "park-cam-A",
            2400,
            0,
            now - 20,
            now + 3600,
            "a" * 64,
            "d" * 64,
        )
        self.reader = self.stack.enter_context(
            SENSOR.W.FocusWitness(self.rack.tty, SENSOR.UID, cal)
        )
        focus_server = SENSOR.E.build_server(self.reader, self.temp / "optical")
        self.serial = "micrometer-082"
        self.cert = dict(
            gauge_id=self.serial,
            calibration_id="lab-certificate-675",
            scope_id=cal.scope_id,
            datum_id="fixture-zero-Z1",
            uncertainty_mm=0.012,
            calibrated_utc=now - 300,
            expires_utc=now + 1800,
        )
        gauge_server = DeviceServer(
            "independent-gauge",
            strict=True,
            programs=False,
            state_dir=self.temp / "gauge",
        )
        device = gauge_server.device(
            "stage-z-gauge", identity={"serialNumber": self.serial}
        )

        @device.property(schema=str, evidence="reported", validity_ms=500)
        def transport_source():
            return self.gauge_source

        @device.property(
            schema={
                "gauge_id": str,
                "calibration_id": str,
                "scope_id": str,
                "datum_id": str,
                "uncertainty_mm": Range(0, None, unit="mm"),
                "calibrated_utc": Range(0, None, unit="s"),
                "expires_utc": Range(0, None, unit="s"),
            },
            evidence="reported",
        )
        def calibration():
            return self.cert

        @device.property(
            schema=Range(-10, 10, unit="mm"), evidence="simulated", validity_ms=250
        )
        def stage_z():
            self.reads += 1
            inject = self.fault if self.reads % 2 == 0 else ""
            if inject != "replay":
                self.seq += 1
            return Reading(
                self.z + (0.02 if inject == "move" else 0),
                source=self.serial if inject != "source" else "other",
                epoch=self.epoch if inject != "restart" else "gauge-power-cycle-5",
                sequence=self.seq,
                uncertainty=0.016,
                evidence="estimated" if inject == "estimated" else "simulated",
                acquired_at_ns=time.time_ns()
                - (10_000_000 if inject == "cached" else 0),
            )

        addresses = []
        for server, name in ((focus_server, "reader"), (gauge_server, "micrometer")):
            address = "unix:" + str(self.temp / f"{name}.sock")
            self.stack.push_async_callback(server.close)
            self.stack.push_async_callback((await server.listen(address)).close)
            addresses.append(address)
        self.cfg = dict(
            focus_reference=dict(
                endpoint=addresses[0],
                uid=cal.uid,
                boot=f"{77:016x}",
                scope_id=cal.scope_id,
                mount_id=cal.mount_id,
                calibration_id=cal.revision,
            ),
            gauge=dict(
                endpoint=addresses[1],
                device="stage-z-gauge",
                gauge_id=self.serial,
                calibration_id=self.cert["calibration_id"],
                datum_id=self.cert["datum_id"],
            ),
            station_id="park-5",
            qualification_id="qualification-7",
            step_mm=0.1,
            hold_error_mm=0.003,
            expires_utc=now + 3600,
        )

    async def fixture_hold(self, direction, target):
        self.z, self.direction = target, direction

    async def test_complete_sweep_records_real_switch_transactions_and_both_gauge_replies(
        self,
    ):
        cfg = self.temp / "commissioning.json"
        cfg.write_text(json.dumps(self.cfg))
        cli = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "triAct.console.park_survey",
            str(cfg),
            str(self.out),
            "--test-fixture",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(60):
                messages = []
                async for line in cli.stderr:
                    fields = line.decode().split(" · ")
                    if len(fields) == 3 and fields[0] in ("rising", "falling"):
                        await self.fixture_hold(fields[0], float(fields[1].split()[0]))
                        cli.stdin.write(b"\n")
                        await cli.stdin.drain()
                    else:
                        messages.append(line.decode())
                self.assertEqual(await cli.wait(), 0, "".join(messages))
                result = json.loads(await cli.stdout.read())
        finally:
            if cli.returncode is None:
                cli.kill()
                await cli.wait()
            cli.stdin.close()
        data = json.loads(self.out.read_bytes())
        self.assertEqual(
            hashlib.sha256(self.out.read_bytes()).hexdigest(), result["survey_sha256"]
        )
        bounds = load_survey(
            self.out,
            result["survey_sha256"],
            self.cfg["focus_reference"],
            test_fixture=True,
        )
        self.assertAlmostEqual(bounds["lo_mm"], -3.631)
        self.assertAlmostEqual(bounds["hi_mm"], -2.069)
        self.assertEqual(data["expires_utc"], self.cert["expires_utc"])
        self.assertEqual(data["sources"]["gauge_identity"]["serialNumber"], self.serial)
        self.assertEqual(data["sources"]["calibration"], self.cert)
        self.assertEqual(data["evidence"], "fixture")
        total = 0
        nonces = set()
        for direction in ("rising", "falling"):
            rows, records = data[direction], data["provenance"][direction]
            self.assertEqual(len(rows), 91)
            self.assertEqual(len(rows), len(records))
            for (z, state), record in zip(rows, records):
                total += 1
                b, a = record["gauge_before"], record["gauge_after"]
                self.assertEqual(
                    [b["observation"]["value"], a["observation"]["value"]], [z, z]
                )
                self.assertEqual(
                    [b["observation"]["sequence"], a["observation"]["sequence"]],
                    [2 * total - 1, 2 * total],
                )
                self.assertEqual(b["observation"]["epoch"], self.epoch)
                switch = record["switch"]
                self.assertEqual(
                    switch["contact_phases"], [0, 2 if state == "inside" else 1, 0]
                )
                self.assertEqual(len(switch["sample_phases"]), 3)
                self.assertLessEqual(b["response_ns"], switch["issued_monotonic_ns"])
                self.assertLessEqual(switch["received_monotonic_ns"], a["request_ns"])
                nonces.add(switch["challenge"])
        self.assertEqual(len(nonces), 182)
        self.assertEqual(self.reads, 364)
        with self.assertRaises(ValueError):
            load_survey(self.out, result["survey_sha256"], self.cfg["focus_reference"])
        with self.assertRaises(FileExistsError):
            await acquire(self.cfg, self.out, self.fixture_hold, test_fixture=True)

    async def test_disconnected_focus_reader_during_sweep_cannot_publish(self):
        async def ready(direction, target):
            await self.fixture_hold(direction, target)
            if self.reads:
                self.rack.fault = "disconnect"

        with self.assertRaisesRegex(ValueError, "complete the park challenge"):
            await acquire(self.cfg, self.out, ready, test_fixture=True)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.reads, 3)

    async def test_production_refuses_native_reader(self):
        with self.assertRaisesRegex(ValueError, "Focus reader transport"):
            await acquire(self.cfg, self.out, self.fixture_hold)
        self.assertEqual(self.reads, 0)
        self.assertFalse(self.out.exists())

    async def test_production_independently_checks_gauge_transport_and_evidence(self):
        # Exercise the second source gate after a supplied reader transport attestation.
        # The stage gauge still advertises simulated displacement even if its tag changes.
        self.reader.transport_source = "hardware-usb"
        with self.assertRaisesRegex(ValueError, "gauge transport"):
            await acquire(self.cfg, self.out, self.fixture_hold)
        self.gauge_source = "hardware"
        with self.assertRaisesRegex(ValueError, "selected evidence"):
            await acquire(self.cfg, self.out, self.fixture_hold)
        self.assertEqual(self.reads, 0)
        self.assertFalse(self.out.exists())

    async def test_live_faults_abort_without_artifact(self):
        for fault in (
            "move",
            "replay",
            "cached",
            "source",
            "estimated",
            "restart",
            "welded",
            "cert",
            "reverse",
            "abort",
        ):
            with self.subTest(fault=fault):
                self.fault, self.seq, self.reads = fault, 0, 0
                original = dict(self.cert)
                calls = 0

                async def ready(direction, target):
                    nonlocal calls
                    calls += 1
                    await self.fixture_hold(direction, target)
                    if fault == "welded":
                        self.rack.fault = "welded"
                    if calls == 2:
                        if fault == "cert":
                            self.cert["uncertainty_mm"] *= 2
                        if fault == "reverse":
                            self.z -= 0.15
                        if fault == "abort":
                            raise EOFError("operator stopped")

                with self.assertRaises((ValueError, EOFError)):
                    await acquire(self.cfg, self.out, ready, test_fixture=True)
                self.assertFalse(self.out.exists())
                self.cert = original

    async def test_declared_non_gauge_source_or_datum_refused_before_first_hold(self):
        self.gauge_source = "hardware"
        with self.assertRaisesRegex(ValueError, "gauge transport"):
            await acquire(self.cfg, self.out, self.fixture_hold, test_fixture=True)
        self.gauge_source = "fixture"
        self.cfg["gauge"]["datum_id"] = "different-installation"
        with self.assertRaisesRegex(ValueError, "datum"):
            await acquire(self.cfg, self.out, self.fixture_hold, test_fixture=True)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.reads, 0)


if __name__ == "__main__":
    unittest.main()
