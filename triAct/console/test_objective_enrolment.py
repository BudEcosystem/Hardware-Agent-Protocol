"""Cold-start the installed OR1 over a native loaded AX05 and the camera SDK contract."""

import asyncio
import base64
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from shutil import copyfile
import sys
import tempfile
import unittest

from bhms.client import Client

from triAct.camera.endpoint import build_server
from triAct.camera.owner import CameraOwner
from triAct.camera.test_camera import Double
from triAct.design.rotary_geometry import dry_seat_positions
from triAct.firmware.gateway import Commission
from triAct.firmware.hub.__main__ import serve
from triAct.firmware.hub.fixture import Fixture, native_fixture
from triAct.firmware.hub.load_fixture import plant_snapshot
from .drive_checkout import CAM, profiles
from .installed import InstalledJob, installed_instrument, read_config
from .micrometer_bench import write_json
from .objective_enrolment import enrol
from .objective_registration import ProbeError, activate
from .test_objective_registration import OpticalPty, UID, served

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


@dataclass
class ColdBench:
    root: Path
    fixture: Fixture
    sdk: Double
    sensor: OpticalPty
    endpoint: str
    config: Path

    async def enrol(self):
        return await enrol(
            read_config(self.config),
            self.endpoint,
            UID,
            "Gemko fixture",
            "OR1 fixture",
            {"4": "4x-A", "40": "40x-B", "10": "10x-C"},
            1,
            self.root / "registration",
        )


@asynccontextmanager
async def cold_bench(start_pulses=0):
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        load = profiles(CAM)["mechanical_play"]
        fixture = stack.enter_context(native_fixture(drive_loads={5: load}))
        raw = fixture.connection.port(5).read()
        p = Commission(
            "AX05",
            raw.uid,
            raw.boot,
            raw.owner,
            raw.encoder,
            raw.invalid_edges,
            0,
            -344,
            344,
            1,
            4,
            688,
            upstream_backlash_pulses=13,
            initial_flank_pulses=6,
        )
        gateway = asyncio.create_task(
            serve(
                fixture.connection,
                [p],
                root / "gateway",
                root / "ports",
                simulated=True,
            )
        )

        async def close():
            gateway.cancel()
            await asyncio.gather(gateway, return_exceptions=True)

        stack.push_async_callback(close)
        async with asyncio.timeout(5):
            while not (root / "ports/ports.json").exists():
                if gateway.done():
                    await gateway
                await asyncio.sleep(0.01)
        if start_pulses:
            # Establish an actual off-detent pose with the normal commissioned
            # motor service before creating the cold optical reader.
            name = "triact-ax05"
            address = json.loads((root / "ports/ports.json").read_text())[name]
            async with await Client.connect(address, strict=True) as client:
                lease = (await client.leases_acquire([name], 6000)).lease.lease_id
                try:
                    op = (
                        await client.actions_invoke(
                            name,
                            "move_relative",
                            {"pulses": start_pulses},
                            operation_key="fixture-preposition",
                            lease_id=lease,
                            wait_ms=4000,
                        )
                    ).operation
                    if (
                        op.state != "completed"
                        or op.result["absolute_pulses"] != start_pulses
                        or op.result["vm_off_mv"] != 0
                    ):
                        raise AssertionError(
                            f"Cannot prepare between-station initial pose: {op}"
                        )
                finally:
                    await client.leases_release(lease)
        pixels = b"".join(
            (500 if (x // 8 + y // 8) % 2 else 3200).to_bytes(2, "little")
            for y in range(64)
            for x in range(64)
        )
        sdk = Double(size=(64, 64), frame_source=lambda sequence: pixels)
        owner = stack.enter_context(
            CameraOwner(
                sdk,
                sdk.selected,
                root / "camera",
                lock_dir=root / "locks",
                timeout_s=1,
            )
        )
        server = build_server(owner)
        stack.push_async_callback(server.close)
        cam = "unix:" + str(root / "camera.sock")
        listener = await server.listen(cam)
        stack.push_async_callback(listener.close)
        seats = dry_seat_positions()

        def barrel():
            position = int.from_bytes(
                os.pread(fixture.plants[5].fileno(), 8, 0), "little", signed=True
            )
            return f"{seats[position]}x" if position in seats else None

        sensor, endpoint = await served(stack, root, barrel, cold=True)
        cfg = {
            "format": 1,
            "test_fixture": True,
            "ports": str(root / "ports/ports.json"),
            "camera_endpoint": cam,
            "camera_output": str(root / "camera"),
            "camera_id": sdk.selected,
            "camera_serial": sdk.serial,
            "axes": {
                "AX05": {
                    "uid": p.uid,
                    "boot": p.boot,
                    "settings": {"4": -324, "10": 0, "40": 324},
                    "seek_radius_pulses": 20,
                }
            },
        }
        config = root / "scope.json"
        write_json(config, cfg)
        yield ColdBench(root, fixture, sdk, sensor, endpoint, config)


class AutonomousRegistration(unittest.IsolatedAsyncioTestCase):
    async def agent_roundtrip(self, root, profile, plant, sdk):
        """Use the public MCP subprocess against the installed HTTP console and live services."""
        async with AsyncExitStack() as stack:
            log = stack.enter_context((root / "agent-stderr.log").open("w"))
            runs = root / "runs"
            console = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "triAct.console",
                "--port",
                "0",
                "--empty",
                "--pace",
                "0",
                "--data",
                str(runs),
                "--instrument",
                str(profile),
                stdout=asyncio.subprocess.PIPE,
                stderr=log,
            )

            async def close_console():
                if console.returncode is None:
                    console.terminate()
                await console.wait()

            stack.push_async_callback(close_console)
            line = await asyncio.wait_for(console.stdout.readline(), 15)
            self.assertIn(b"http://127.0.0.1:", line, line)
            origin = line.decode().split()[-1]
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            chan = await stack.enter_async_context(stdio_client(params, errlog=log))
            client = await stack.enter_async_context(ClientSession(*chan))
            await client.initialize()

            async def call(tool, **args):
                response = await client.call_tool(tool, args)
                self.assertFalse(response.isError, str(response.content[:1])[:1800])
                return response

            opened = (
                await call(
                    "open_session",
                    backend="installed",
                    stand="gemko",
                    goal="Capture the registered 40× fixture field, then restore the 10× barrel.",
                )
            ).structuredContent
            rid = opened["run_id"]
            folder = runs / rid
            self.assertEqual(opened["result"]["mode"], "test_fixture")

            async def journey(key, target):
                args = dict(
                    run_id=rid,
                    key=key,
                    magnification=target,
                    reason=f"Seat and verify the registered {target}× barrel.",
                )
                before = plant_snapshot(plant)
                response = (await call("set_objective", **args)).structuredContent[
                    "result"
                ]
                after = plant_snapshot(plant)
                op = response["operation"]
                result = op["result"]
                stops = [s for station in op["stations"] for s in station["stops"]]
                self.assertEqual(
                    op["child_operation_ids"], [s["operation_id"] for s in stops]
                )
                self.assertEqual(op["last_move"]["id"], op["child_operation_ids"][-1])
                self.assertEqual(result["move_count"], len(stops))
                gross = sum(abs(s["pulses"]) for s in stops)
                self.assertEqual(result["gross_commanded_pulses"], gross)
                self.assertEqual(
                    after["emitted_steps"] - before["emitted_steps"], gross
                )
                self.assertEqual(
                    op["arguments"]["pulses"],
                    result["absolute_pulses"] - result["start_absolute_pulses"],
                )
                self.assertEqual(
                    result["raw_delta_edges"],
                    result["encoder_edges"] - result["start_encoder_edges"],
                )
                self.assertEqual(
                    result["delta_edges"],
                    result["raw_delta_edges"] * result["encoder_sign"],
                )
                self.assertEqual(
                    op["objective_identity"]["after"]["objective"], f"{target}x"
                )
                self.assertEqual(result["vm_off_mv"], 0)
                replay = (await call("set_objective", **args)).structuredContent[
                    "result"
                ]
                self.assertEqual(op, replay["operation"])
                repeated = plant_snapshot(plant)
                self.assertEqual(repeated, after)
                return op, dict(
                    key=key,
                    target=target,
                    operation_id=op["id"],
                    child_operation_ids=op["child_operation_ids"],
                    start_pulses=result["start_absolute_pulses"],
                    landing_pulses=result["absolute_pulses"],
                    commanded_pulses=op["arguments"]["pulses"],
                    encoder_delta=result["delta_edges"],
                    gross_emitted_steps=gross,
                    replay_extra_steps=repeated["emitted_steps"]
                    - after["emitted_steps"],
                    barrel_id=op["objective_identity"]["barrel_id"],
                    seat_epoch=op["objective_identity"]["after"]["seat_epoch"],
                )

            outward, forward = await journey("seat-40", 40)
            photo_args = dict(
                run_id=rid,
                key="capture-40",
                reason="Capture the seated 40× reference field.",
            )
            photo = await call("capture", **photo_args)
            frame = photo.structuredContent["result"]
            record = folder / "raw" / (frame["frame_id"] + ".json")
            metadata = json.loads(record.read_text())
            identity = frame["objective_identity"]
            self.assertEqual(metadata["objective_identity"], identity)
            start, end = identity["before"], identity["after"]
            self.assertEqual([start["objective"], end["objective"]], ["40x", "40x"])
            self.assertEqual(start["seat_epoch"], end["seat_epoch"])
            for name in ("uid", "boot", "service_epoch", "continuity_epoch", "source"):
                self.assertEqual(start[name], end[name])
            self.assertLess(start["seq"], end["seq"])
            self.assertNotEqual(start["challenge"], end["challenge"])
            self.assertEqual(identity["barrel_id"], "40x-B")
            raw = root / "camera" / metadata["raw"]
            self.assertEqual(
                hashlib.sha256(raw.read_bytes()).hexdigest(), frame["pixel_sha256"]
            )
            self.assertEqual(frame["pixel_sha256"], identity["pixel_sha256"])
            preview = base64.b64decode(
                next(b.data for b in photo.content if b.type == "image"), validate=True
            )
            self.assertEqual(preview, (folder / frame["frame"]).read_bytes())
            pulled = sum(h.pulls for h in sdk.opens)
            again = await call("capture", **photo_args)
            self.assertEqual(again.structuredContent, photo.structuredContent)
            extra_pulls = sum(h.pulls for h in sdk.opens) - pulled
            self.assertEqual(extra_pulls, 0)
            _, back = await journey("return-10", 10)
            done = (
                await call(
                    "finish_session",
                    run_id=rid,
                    key="finished",
                    summary="Captured the independently seated 40× field and returned to 10×.",
                )
            ).structuredContent["result"]
            self.assertEqual(done["last_frame"], frame["frame"])
            self.assertEqual(done["state"]["objective_reader"]["objective"], "10x")
            async with asyncio.timeout(5):
                while (run := json.loads((folder / "run.json").read_text()))[
                    "status"
                ] == "running":
                    await asyncio.sleep(0.02)
            self.assertEqual(run["status"], "complete")
            self.assertEqual(
                json.loads((folder / "agent-result.json").read_text()), done
            )
            events = [
                json.loads(line)
                for line in (folder / "events.jsonl").read_text().splitlines()
            ]
            self.assertEqual(
                [e["operation_id"] for e in events if e["kind"] == "turret"],
                forward["child_operation_ids"] + back["child_operation_ids"],
            )
            summary = dict(
                schema="triact.external-turret-session/1",
                run_id=rid,
                backend=run["backend"],
                evidence=run["mode"],
                transport="MCP over stdio → installed HTTP console → BHMS",
                status=run["status"],
                goal=done["goal"],
                summary=done["summary"],
                moves=[forward, back],
                capture=dict(
                    frame_id=metadata["frame_id"],
                    camera_operation_id=metadata["operation_id"],
                    pixel_sha256=frame["pixel_sha256"],
                    preview_sha256=hashlib.sha256(preview).hexdigest(),
                    before_id=start["id"],
                    after_id=end["id"],
                    seat_epoch=end["seat_epoch"],
                    barrel_id=identity["barrel_id"],
                    replay_extra_sdk_pulls=extra_pulls,
                ),
                final_barrel=done["state"]["objective_reader"],
            )
            return summary, outward, record, raw, folder / frame["frame"], events

    async def test_between_stations_on_cold_boot_registers_all_dry_barrels(self):
        asyncio.get_running_loop().set_debug(False)
        for start in (162, -113):
            with self.subTest(initial_rotor_pulses=start):
                async with cold_bench(start) as bench:
                    plant = bench.fixture.plants[5]
                    initial_mechanics = plant_snapshot(plant)
                    self.assertEqual(initial_mechanics["rotor_pulses"], start)
                    self.assertNotIn(
                        initial_mechanics["knob_pulses"], dry_seat_positions()
                    )
                    self.assertFalse((bench.root / "registration").exists())
                    original = bench.config.read_bytes()
                    binding = await bench.enrol()
                    registration = json.loads(Path(binding["registration"]).read_text())
                    self.assertEqual(
                        hashlib.sha256(
                            Path(binding["registration"]).read_bytes()
                        ).hexdigest(),
                        binding["sha256"],
                    )
                    initial = registration["automatic"]["initial"]
                    self.assertEqual(
                        (
                            initial["state"],
                            initial["candidate_objective"],
                            initial["objective"],
                        ),
                        ("transit", None, None),
                    )
                    self.assertEqual(initial["bits"][-1], 0)
                    self.assertEqual(initial["departure"], initial["raw"][-1])
                    self.assertGreaterEqual(initial["seat_epoch"], 1)
                    departure = registration["automatic"]["departure"]
                    if start == 162:
                        # Already at the dry sector's midpoint, so no positioning
                        # MOVE was needed before beginning the optical seat search.
                        self.assertEqual(departure, [])
                    else:
                        self.assertEqual([d["position"] for d in departure], [-162])
                        self.assertEqual(departure[0]["optics"]["state"], "transit")
                        self.assertEqual(
                            departure[0]["motion"]["result"]["vm_off_mv"], 0
                        )
                    first = registration["automatic"]["first_landing"]["witness"]
                    self.assertEqual(
                        (first["state"], first["objective"]), ("seated", "10x")
                    )
                    self.assertGreater(first["seq"], initial["seq"])
                    self.assertNotEqual(first["challenge"], initial["challenge"])
                    self.assertEqual(first["boot"], initial["boot"])
                    self.assertEqual(
                        first["continuity_epoch"], initial["continuity_epoch"]
                    )
                    self.assertEqual(
                        {
                            v["witness"]["objective"]
                            for v in registration["barrels"].values()
                        },
                        {"4x", "10x", "40x"},
                    )
                    activate(bench.config, original, binding)
                    async with installed_instrument(
                        read_config(bench.config), lambda: False
                    ) as device:
                        state = await device.axis_state("AX05")
                        w = await device.seated_objective(state)
                    self.assertEqual(w["objective"], "10x")
                    self.assertEqual(
                        dry_seat_positions()[plant_snapshot(plant)["knob_pulses"]], 10
                    )
                    self.assertEqual(state["vm_mv"], 0)
                    self.assertFalse(state["motor_permit"])

    async def test_startup_reader_fault_cannot_bind_move_or_expose(self):
        asyncio.get_running_loop().set_debug(False)
        for fault in ("line", "open"):
            with self.subTest(electrical_fault=fault):
                async with cold_bench() as bench:
                    p = bench.fixture.plants[5]
                    initial = plant_snapshot(p)
                    hub = bench.fixture.connection.info()
                    before = bench.config.read_bytes()
                    pulls = sum(h.pulls for h in bench.sdk.opens)
                    bench.sensor.fault = fault
                    with self.assertRaises(ProbeError) as refusal:
                        await bench.enrol()
                    rejected = refusal.exception
                    self.assertEqual(rejected.kind, "optics")
                    self.assertEqual(rejected.observation["state"], "invalid")
                    self.assertIsNone(rejected.observation["objective"])
                    self.assertIsNone(rejected.observation["candidate_objective"])
                    bursts = rejected.observation["raw"]
                    self.assertEqual(len(bursts), 3)
                    if fault == "line":
                        self.assertTrue(all(frame[2][5] == 2 for frame in bursts))
                    else:
                        self.assertEqual(bursts[0][0][0], 1023)
                    self.assertFalse((bench.root / "registration").exists())
                    self.assertEqual(bench.config.read_bytes(), before)
                    self.assertNotIn("objective_reader", read_config(bench.config))
                    self.assertEqual(plant_snapshot(p), initial)
                    self.assertEqual(initial["emitted_steps"], 0)
                    current = bench.fixture.connection.info()
                    self.assertEqual(
                        (current.generation, current.active), (hub.generation, 0)
                    )
                    raw = bench.fixture.connection.port(5).read()
                    self.assertEqual((raw.owner, raw.vm_mv, raw.permit), (0, 0, False))
                    async with installed_instrument(
                        read_config(bench.config), lambda: False
                    ) as device:
                        dest = bench.root / "unregistered-capture"
                        dest.mkdir()
                        job = InstalledJob(
                            device, dest, lambda event: None, lambda: False, None
                        )
                        with self.assertRaisesRegex(
                            ValueError,
                            "independent optical barrel and seat registration",
                        ):
                            await job.capture(
                                "Check acquisition refusal after invalid startup optics."
                            )
                        self.assertFalse((dest / "raw").exists())
                    self.assertEqual(sum(h.pulls for h in bench.sdk.opens), pulls)
                    self.assertEqual(plant_snapshot(p), initial)

    async def test_cold_loaded_registration_capture_recall_and_sensor_fault(self):
        asyncio.get_running_loop().set_debug(False)
        async with cold_bench() as bench:
            root, fixture, sdk, sensor, config = (
                bench.root,
                bench.fixture,
                bench.sdk,
                bench.sensor,
                bench.config,
            )
            original = config.read_bytes()
            binding = await bench.enrol()
            activate(config, original, binding)
            with self.assertRaisesRegex(ValueError, "changed"):
                activate(config, original, binding)
            registration = json.loads(
                (root / "registration/registration.json").read_text()
            )
            seed = registration["automatic"]["initial"]
            self.assertEqual(
                (
                    seed["state"],
                    seed["candidate_objective"],
                    seed["objective"],
                    seed["seat_epoch"],
                ),
                ("candidate", "10x", None, 0),
            )
            self.assertTrue(
                all(
                    entry["witness"]["objective"] == k + "x"
                    for k, entry in registration["barrels"].items()
                )
            )
            stored = root / "registration/objective-state.json"
            before = json.loads(stored.read_text())
            self.assertTrue(before["arrivals"])
            agent = None
            with self.subTest(
                "external stdio agent, installed console and native rack"
            ):
                if ClientSession is None:
                    if os.environ.get("TRIACT_TURRET_REVIEW"):
                        self.fail(
                            "Install the MCP client before exporting the external run."
                        )
                    self.skipTest(
                        "Install the optional MCP client for external stdio coverage."
                    )
                agent = await self.agent_roundtrip(root, config, fixture.plants[5], sdk)
            (root / "capture").mkdir()
            events = []
            async with installed_instrument(
                read_config(config), lambda: False
            ) as device:
                job = InstalledJob(
                    device, root / "capture", events.append, lambda: False, None
                )
                move = await device.objective(40)
                await job.capture(
                    "Check the independently witnessed 40× camera exposure."
                )
                self.assertTrue(
                    any(
                        s["reason"] == "recalled landing"
                        for s in move["stations"][0]["stops"]
                    )
                )
                child_ids = [
                    stop["operation_id"]
                    for station in move["stations"]
                    for stop in station["stops"]
                ]
                self.assertEqual(move["child_operation_ids"], child_ids)
                self.assertEqual(move["last_move"]["id"], child_ids[-1])
                self.assertNotIn(move["id"], child_ids)
                self.assertEqual(move["result"]["move_count"], len(child_ids))
                self.assertEqual(
                    move["result"]["raw_delta_edges"],
                    move["result"]["encoder_edges"]
                    - move["result"]["start_encoder_edges"],
                )
                self.assertEqual(
                    move["result"]["delta_edges"], move["result"]["raw_delta_edges"]
                )
                self.assertNotEqual(
                    move["result"]["delta_edges"],
                    move["last_move"]["result"]["delta_edges"],
                )
                self.assertTrue(any(e["kind"] == "turret" for e in events))
                receipt = move["objective_identity"]
                self.assertEqual(receipt["after"]["objective"], "40x")
                self.assertTrue((root / "capture/raw").is_dir())
                # Electrical loss during the next seek must withhold a frame and further motion.
                logged = device.turret_event

                def disconnect(row):
                    logged(row)
                    sensor.fault = "open"

                device.turret_event = disconnect
                with self.assertRaises((RuntimeError, ValueError)):
                    await device.objective(4)
                snapshot = plant_snapshot(fixture.plants[5])
                sensor.fault = None
                with self.assertRaises((RuntimeError, ValueError)):
                    await device.objective(10)
                with self.assertRaises((RuntimeError, ValueError)):
                    await job.capture("Attempt after optical fault.")
                self.assertEqual(snapshot, plant_snapshot(fixture.plants[5]))
                state = fixture.connection.port(5).read()
                self.assertFalse(state.permit)
                self.assertEqual(state.vm_mv, 0)
                self.assertEqual(
                    json.loads(stored.read_text())["status"], "quarantined"
                )
            if target := os.environ.get("TRIACT_TURRET_REVIEW"):
                self.assertIsNotNone(
                    agent,
                    "The exported review requires a completed external agent session.",
                )
                summary, outward, record, raw, preview, activity = agent
                target = Path(target)
                target.mkdir(exist_ok=True, parents=True)
                write_json(target / "registration.json", registration)
                write_json(target / "verified-move.json", outward)
                write_json(
                    target / "optical-fault.json", json.loads(stored.read_text())
                )
                write_json(target / "activity.json", activity)
                write_json(target / "agent-session.json", summary)
                copyfile(record, target / "accepted-frame.json")
                copyfile(raw, target / "accepted-frame.raw")
                copyfile(preview, target / "accepted-preview.png")
