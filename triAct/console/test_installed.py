"""Use the installed console path with the native carrier and a camera SDK contract fixture."""

import asyncio
import base64
from contextlib import AsyncExitStack
import hashlib
from importlib import import_module
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np
from PIL import Image
from triAct.camera.endpoint import build_server
from triAct.camera.owner import CameraOwner
from triAct.camera.test_camera import Double
from triAct.firmware.gateway import Commission
from triAct.loader.client import HubLoader, Op
from triAct.loader.endpoint import LoaderCommission
from triAct.loader.test_contacts import ContactFixture
from triAct.firmware.hub.__main__ import serve
from triAct.firmware.hub.fixture import native_fixture
from .agent_stdio import LocalConsole

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class InstalledConsole(unittest.IsolatedAsyncioTestCase):
    async def test_entrypoint_limits_acquisition_and_replay(self):
        # Exercise the same event-loop scheduling as the installed service. Asyncio's
        # per-callback debug traces compete with the native rack's 50 ms sensor windows.
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            contacts, outputs = root / "contacts", root / "outputs"
            plant = ContactFixture(contacts, outputs)
            fixture = stack.enter_context(
                native_fixture(loader_sensors=contacts, loader_actuators=outputs)
            )
            sensor_test = import_module("triAct.firmware.focus-sensor.test_sensor")
            witness = sensor_test.W

            def station():
                # A distinct input follows the native motor process's actual emitted pulses.
                pulses = int.from_bytes(
                    os.pread(fixture.plants[1].fileno(), 8, 0), "little", signed=True
                )
                z = -2.90 + pulses * 0.002
                return min(1.0, max(0.0, (-2.75 - z) / 0.5)), -3.52 <= z <= -2.22

            station_rack = sensor_test.Rack(sensor_test.build_wire(root), station)
            stack.callback(station_rack.close)
            now = time.time()
            optical_cal = witness.Calibration(
                sensor_test.UID,
                "fixture-stand",
                "fixture-clamp",
                2400,
                0,
                now - 10,
                now + 3600,
                "a" * 64,
                "b" * 64,
            )
            reader = stack.enter_context(
                witness.FocusWitness(station_rack.tty, sensor_test.UID, optical_cal)
            )
            optical_server = sensor_test.E.build_server(reader, root / "reader")
            stack.push_async_callback(optical_server.close)
            optical_address = "unix:" + str(root / "focus.sock")
            optical_listener = await optical_server.listen(optical_address)
            stack.push_async_callback(optical_listener.close)
            z_gauge = [i / 20 for i in range(-130, 51)]

            def sweep(points, lo, hi):
                return [[z, "inside" if lo <= z <= hi else "outside"] for z in points]

            survey = dict(
                schema="triact.focus-park/1",
                evidence="fixture",
                station_id="station-3",
                qualification_id="qual-1",
                gauge_id="native-Z",
                uid=sensor_test.UID,
                scope_id=optical_cal.scope_id,
                mount_id=optical_cal.mount_id,
                surveyed_utc=now - 1,
                expires_utc=now + 3600,
                uncertainty_mm=0.02,
                rising=sweep(z_gauge, -3.52, -2.22),
                falling=sweep(z_gauge[::-1], -3.55, -2.25),
            )
            survey_path = root / "park.json"
            survey_path.write_text(json.dumps(survey))
            boot = HubLoader(fixture.connection, None).command(Op.READ).boot
            loader = LoaderCommission(
                "Test cassette",
                "Test registration",
                f"{boot:016x}",
                ("blank", "gauge", "", "", "", ""),
            )
            configs, fitted = [], {}
            for number in range(1, 10):
                initial = fixture.connection.port(number).read()
                axis = f"AX{number:02d}"
                configs.append(
                    Commission(
                        axis,
                        initial.uid,
                        initial.boot,
                        initial.owner,
                        initial.encoder,
                        initial.invalid_edges,
                        0,
                        -1000 if number == 1 else -100,
                        1000 if number == 1 else 100,
                        1,
                        2,
                        85,
                    )
                )
                fitted[axis] = dict(
                    uid=initial.uid, boot=initial.boot, pulses_per_turn=400
                )
            fitted["AX05"]["settings"] = {"10": 0, "40": 40}
            fitted["AX06"]["settings"] = {"20": 0, "40": 20, "60": 40, "80": 60, "100": 80}
            fitted["AX08"]["settings"] = {"ocular": 0, "camera": 20}
            gateway = asyncio.create_task(
                serve(
                    fixture.connection,
                    configs,
                    root / "state",
                    root / "ports",
                    simulated=True,
                    loader_profile=loader,
                )
            )

            async def close_gateway():
                gateway.cancel()
                await asyncio.gather(gateway, return_exceptions=True)

            stack.push_async_callback(close_gateway)
            for _ in range(300):
                if (root / "ports/ports.json").is_file():
                    break
                if gateway.done():
                    await gateway
                await asyncio.sleep(0.02)
            y, x = np.indices((128, 128))
            marks = ((x < 61) & (y > 10) & (y < 117) & (x % 16 < 7)) | (
                (x >= 67) & (y > 10) & (y < 60) & (y % 14 < 6)
            )
            radius = np.hypot(x - 94, y - 92)
            marks |= ((radius > 8) & (radius < 14)) | ((radius > 21) & (radius < 27))
            spectrum = np.fft.rfft2(np.where(marks, 550.0, 3250.0))
            frequencies = (
                np.fft.fftfreq(128)[:, None] ** 2 + np.fft.rfftfreq(128)[None, :] ** 2
            )

            interrupt_optical_exposure = False

            def sensor_frame(sequence):
                if interrupt_optical_exposure:
                    objective_plant.fault = "unseated"
                count = int.from_bytes(
                    os.pread(fixture.plants[1].fileno(), 8, 0), "little", signed=True
                )
                sigma = min(5.0, 0.55 + abs(count + 40) * 0.31)
                # The camera coupling follows the two emitted spindle pulse counters.
                # The console under test never receives these gains.
                sx, sy = (
                    int.from_bytes(
                        os.pread(fixture.plants[j].fileno(), 8, 0),
                        "little",
                        signed=True,
                    )
                    for j in (3, 4)
                )
                dx, dy = -0.55 * (sx - 20) + 0.20 * sy, 0.15 * (sx - 20) + 0.45 * sy
                phase = (
                    np.fft.fftfreq(128)[:, None] * dy
                    + np.fft.rfftfreq(128)[None, :] * dx
                )
                blurred = np.fft.irfft2(
                    spectrum
                    * np.exp(
                        -2 * np.pi**2 * sigma**2 * frequencies - 2j * np.pi * phase
                    ),
                    s=(128, 128),
                )
                noise = np.random.default_rng(sequence).normal(0, 2, (128, 128))
                lamp = int.from_bytes(os.pread(fixture.plants[6].fileno(), 8, 0), "little", signed=True)
                light = 0.45 + lamp * 0.0068
                return np.rint(blurred * light + noise).clip(0, 4095).astype("<u2").tobytes()

            sdk = Double(size=(128, 128), frame_source=sensor_frame)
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
            address = "unix:" + str(root / "camera.sock")
            listener = await server.listen(address)
            stack.push_async_callback(listener.close)
            config = dict(
                format=1,
                name="Gemko bench fixture",
                test_fixture=True,
                fit_revision="fixture-retained-logic-" + fixture.digest,
                ports="ports/ports.json",
                camera_endpoint=address,
                camera_output="camera",
                camera_id=sdk.selected,
                camera_serial=sdk.serial,
                illumination=dict(qualification_id="fixture-lamp-led-1", settle_ms=10, min_pct=20, max_pct=100),
                axes=fitted,
                focus_reference=dict(
                    endpoint=optical_address,
                    uid=reader.uid,
                    boot=f"{77:016x}",
                    scope_id=optical_cal.scope_id,
                    mount_id=optical_cal.mount_id,
                    calibration_id=optical_cal.revision,
                ),
                park_survey=dict(
                    path=survey_path.name,
                    sha256=hashlib.sha256(survey_path.read_bytes()).hexdigest(),
                ),
                focus_home=dict(
                    axis="AX01",
                    qualification_id="qual-1",
                    park_station_id="station-3",
                    calibration_id=optical_cal.revision,
                    stage_sign=1,
                    encoder_sign=1,
                    coarse_pulses=25,
                    fine_pulses=5,
                    min_mm_per_pulse=0.00199,
                    max_mm_per_pulse=0.00201,
                    directional_slack_mm=0.004,
                    stop_allowance_mm=0.00005,
                    objective_axis_position=0,
                ),
                camera_focus=dict(
                    qualification_id="fixture-dry-40",
                    slide_ids=["gauge"],
                    dry_objective=40,
                    coarse_axis_position=0,
                    xy_window_pulses=[[-30, 30], [-30, 30]],
                    focus_window_pulses=[-70, -30],
                    step_pulses=10,
                    encoder_sign=1,
                    max_mm_per_pulse=0.00201,
                    stop_allowance_mm=0.00005,
                    max_path_mm=0.40,
                    settle_ms=0,
                ),
                loader=dict(
                    cassette_id=loader.cassette_id,
                    registration_id=loader.registration_id,
                ),
            )
            from .test_objective_registration import fixture_registration
            objective_plant, config["objective_reader"] = await fixture_registration(
                stack, root, {**config, "ports": root / "ports/ports.json"}, fixture
            )
            cfg = root / "instrument.json"
            cfg.write_text(json.dumps(config))
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "triAct.console",
                "--port",
                "0",
                "--pace",
                "0",
                "--empty",
                "--data",
                str(root / "runs"),
                "--instrument",
                str(cfg),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

            async def close_console():
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()

            stack.push_async_callback(close_console)
            line = await asyncio.wait_for(proc.stdout.readline(), 10)
            self.assertIn(b"http://127.0.0.1:", line)
            origin = line.decode().split()[-1]
            client = LocalConsole(origin)
            external = None
            if ClientSession is not None:
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "triAct.console.agent_stdio", "--url", origin],
                )
                errlog = stack.enter_context(open(os.devnull, "w"))
                channels = await stack.enter_async_context(
                    stdio_client(params, errlog=errlog)
                )
                external = await stack.enter_async_context(ClientSession(*channels))
                await external.initialize()
            run = (
                await client.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        goal="Focus on slide 02, learn how both knobs move a mark and verify the stage correction.",
                        backend="installed",
                        cassette=True,
                    ),
                )
            )["run"]
            self.assertEqual(run["mode"], "test_fixture")
            rid = run["id"]
            previews = {}

            async def command(key, action, **fields):
                reason = {
                    "first-flag": "Check the focus flag before moving the stage.",
                    "bad-flag": "Verify that an electrically open reader blocks the focus motor.",
                    "seek-edge": "Find the focus reference with the stage in its measured park band.",
                    "focus-image": "Focus the 40× objective on the loaded gauge using fresh raw images.",
                    "set-field": "Bring the median field intensity to 68% of camera range by turning the lamp dial.",
                    "jog": "Check the fitted X-axis ratio and its released motor voltage.",
                    "lens": "Select the registered objective for acquisition.",
                    "beam": "Direct the light to the camera port.",
                    "load": "Load the registered gauge from the second shelf.",
                    "put-back": "Return the gauge to its original shelf.",
                    "learn-stage": "Measure each stage knob from the images and check the combined movement before saving the map.",
                    "center-feature": "Use the saved stage registration to calculate the move from the last image.",
                    "check-landing": "Compare the achieved image displacement with the requested one.",
                    "end": "Verified the stage correction from camera images and returned the gauge to slot 02.",
                }.get(key, "Read the fitted instrument and verify the acquisition.")
                if external is not None and action in (
                    "objective",
                    "read_objective_identity",
                    "capture",
                    "home_focus",
                    "adjust_illumination",
                    "autofocus",
                    "stage_frame",
                    "calibrate_stage",
                    "plan_stage_shift",
                    "verify_stage_shift",
                ):
                    out = await external.call_tool(
                        (
                            "capture_stage_reference"
                            if action == "stage_frame"
                            else "set_objective" if action == "objective" else action
                        ),
                        {"run_id": rid, "key": key, "reason": reason, **fields},
                    )
                    self.assertFalse(out.isError, str(out.content[:1])[:1500])
                    if action in ("stage_frame", "adjust_illumination"):
                        image = next(
                            block for block in out.content if block.type == "image"
                        )
                        with Image.open(BytesIO(base64.b64decode(image.data))) as im:
                            previews[key] = np.array(im)
                    return out.structuredContent["result"]
                return await client.command(rid, key, action, reason, **fields)

            pose = (await command("read", "read"))["state"]
            self.assertEqual(len(pose["spindles"]), 9)
            self.assertNotIn("x_um", pose)
            self.assertEqual(pose["referenced_settings"]["objective"], "10")
            seated = (await command("inspect-barrel", "read_objective_identity"))[
                "objective_identity"
            ]
            self.assertEqual(seated["barrel_id"], "Barrel-10-A")
            self.assertEqual(len(seated["witness"]["raw"]), 3)
            first = await command("first-flag", "focus_read")
            self.assertEqual(first["operation"]["result"]["state"], "edge")
            before = station_rack.n
            self.assertEqual(await command("first-flag", "focus_read"), first)
            self.assertEqual(station_rack.n, before)
            station_rack.fault = "open_eol"
            with self.assertRaisesRegex(ValueError, "Focus evidence refused"):
                await command("bad-flag", "drive", axis="AX01", pulses=10)
            self.assertAlmostEqual(station()[0], 0.3)
            await plant.key()
            home = (await command("seek-edge", "home_focus"))["focus_home_receipt"]
            self.assertEqual(home["status"], "referenced")
            self.assertGreater(len(home["steps"]), 5)
            self.assertTrue(home["prior_gateway_coordinates_preserved"])
            self.assertTrue(home["park"]["in_band"])
            notes = (await command("recall-home", "recall", topic="focus.home"))[
                "observations"
            ]
            self.assertEqual(
                notes[0]["evidence"][0]["operation_id"],
                home["datum"]["optical"]["operation_id"],
            )
            self.assertLess(abs(station()[0] - 0.5), 0.05)
            home_position = fixture.connection.port(1).read().encoder
            self.assertEqual(
                (await command("seek-edge", "home_focus"))["focus_home_receipt"], home
            )
            self.assertEqual(fixture.connection.port(1).read().encoder, home_position)
            with self.assertRaisesRegex(ValueError, "commissioned travel"):
                await command("too-far", "drive", axis="AX03", pulses=110)
            moved = await command("jog", "jog", axis="stage_x_knob", revolutions=0.05)
            self.assertEqual(moved["operation"]["result"]["absolute_pulses"], 20)
            self.assertEqual(
                await command("jog", "jog", axis="stage_x_knob", revolutions=0.05),
                moved,
            )
            self.assertLess(moved["state"]["spindles"]["AX03"]["vm_mv"], 1000)
            for key, action, fields in (
                ("lens", "objective", dict(magnification=40)),
                ("beam", "optic", dict(control="beam_path", value="camera")),
            ):
                await command(key, action, **fields)
            inventory = (await command("slots", "inventory"))["loader"]
            self.assertFalse(inventory["uncertain"])
            self.assertEqual(inventory["registered_slots"][1], "gauge")
            # The loader uses the same single initial key edge as optical homing.
            load_args = dict(
                direction="load",
                slide_id="gauge",
                slot_number=2,
                expected_tick=inventory["tick"],
            )
            motion = asyncio.create_task(command("load", "transfer", **load_args))
            await plant.sensors_for_transfer(True, slot=2)
            loaded = await motion
            self.assertEqual(loaded["loader"]["stage"], "gauge")
            self.assertTrue(loaded["operation"]["result"]["rail_off"])
            self.assertEqual(await command("load", "transfer", **load_args), loaded)
            focused = (await command("focus-image", "autofocus"))["autofocus_receipt"]
            self.assertEqual(focused["status"], "focused")
            lamp_args = dict(target_fraction=0.68, tolerance_fraction=0.025)
            light = (await command("set-field", "adjust_illumination", **lamp_args))["illumination"]
            self.assertEqual(light["status"], "confirmed", light)
            self.assertGreater(light["final_brightness_pct"], 80)
            self.assertLess(light["final_brightness_pct"], 100)
            self.assertTrue(light["moves"])
            self.assertLess(light["samples"][0]["median_fraction"], 0.4)
            self.assertTrue(all(abs(s["median_fraction"]-0.68) <= 0.025 for s in light["samples"][-2:]))
            self.assertNotEqual(light["samples"][-1]["frame_id"], light["samples"][-2]["frame_id"])
            self.assertTrue(all(m["pod_axis"] == "AX06" and m["result"]["vm_off_mv"] < 1000 for m in light["moves"]))
            self.assertEqual((await command("set-field", "adjust_illumination", **lamp_args))["illumination"], light)
            self.assertEqual((await command("recall-lamp", "recall", topic="illumination.field"))["observations"][0]["evidence"][0]["frame"], light["samples"][-1]["frame"])
            notes = (await command("recall-focus", "recall", topic="focus.image"))[
                "observations"
            ]
            self.assertEqual(notes[0]["evidence"][0]["frame"], focused["best_frame"])
            self.assertEqual(focused["best_position_pulses"], -40)
            self.assertEqual(len(focused["samples"]), 8)
            self.assertEqual(len({s["frame_id"] for s in focused["samples"]}), 8)
            self.assertEqual(
                (await command("focus-image", "autofocus"))["autofocus_receipt"],
                focused,
            )
            snap = await command("image", "capture")
            identity = snap["objective_identity"]
            self.assertEqual(identity["barrel_id"], "Barrel-40-A")
            self.assertEqual(
                identity["before"]["seat_epoch"], identity["after"]["seat_epoch"]
            )
            self.assertGreater(identity["after"]["seq"], identity["before"]["seq"])
            self.assertEqual(identity["after"]["source"], "fixture")
            archived = json.loads(
                (root / "runs" / rid / "raw" / (snap["frame_id"] + ".json")).read_text()
            )
            self.assertEqual(archived["objective_identity"], identity)
            self.assertEqual(await command("image", "capture"), snap)
            actual = (root / "camera" / snap["sensor"]["raw"]).read_bytes()
            array = np.load(root / "runs" / rid / snap["raw_frame"], allow_pickle=False)
            self.assertEqual(array.tobytes(), actual)
            self.assertEqual(hashlib.sha256(actual).hexdigest(), snap["pixel_sha256"])
            self.assertEqual(array.shape, (128, 128))
            self.assertEqual(actual, sdk.last_payload)
            self.assertEqual(
                snap["state"]["referenced_settings"],
                {"objective": "40", "beam_path": "camera"},
            )
            self.assertEqual(snap["sensor"]["fourcc"], "RGGB")
            self.assertEqual(snap["sensor"]["serial"], sdk.serial)
            refs = []

            async def probe(name, x=0, y=0):
                for axis, count in (("AX03", x), ("AX04", y)):
                    if count:
                        await command(name + axis, "drive", axis=axis, pulses=count)
                refs.append(name)
                return await command(name, "stage_frame")

            await probe("stage-origin")
            await probe("stage-x", 20)
            await probe("return-x", -20)
            await probe("stage-y", y=20)
            await probe("return-y", y=-20)
            await probe("diagonal", 10, 10)
            registration = await command(
                "learn-stage", "calibrate_stage", frame_keys=list(refs)
            )
            model = registration["stage_registration"]
            np.testing.assert_allclose(
                model["matrix_px_per_pulse"], [[-0.55, 0.20], [0.15, 0.45]], atol=0.035
            )
            self.assertLess(model["validation_error_px"], 1)
            memory = await command("recall-stage", "recall", topic="stage.registration")
            self.assertEqual(
                memory["observations"][0]["evidence"][0]["registration"], model
            )
            await probe("verify-from")
            last = await probe("verify-to", 10, 10)
            plan = (
                await command(
                    "center-feature",
                    "plan_stage_shift",
                    registration_run=rid,
                    registration_key="learn-stage",
                    frame_keys=refs[-2:],
                    delta_x_px=3.5,
                    delta_y_px=-6.0,
                )
            )["stage_plan"]
            np.testing.assert_allclose(plan["relative_pulses"], [-10, -10], atol=1)
            corrected = await probe("centered", *plan["relative_pulses"])
            from .stage_registration import image_shift
            from .camera_focus import native_region

            imgs = [
                native_region(root / "runs" / rid / f["raw_frame"], f["sensor"])[0]
                for f in (last, corrected)
            ]
            actual = image_shift(*imgs, 2)["shift_xy_px"]
            np.testing.assert_allclose(actual, [3.5, -6.0], atol=0.8)
            checked = (
                await command(
                    "check-landing",
                    "verify_stage_shift",
                    plan_key="center-feature",
                    observed_frame_key="centered",
                )
            )["stage_result"]
            self.assertEqual(checked["status"], "verified")
            np.testing.assert_allclose(checked["shift_xy_px"], actual)
            req = dict(
                direction="return",
                slide_id="gauge",
                slot_number=2,
                expected_tick=loaded["loader"]["tick"],
            )
            move = asyncio.create_task(command("put-back", "transfer", **req))
            await plant.sensors_for_transfer(False, slot=2)
            returned = await move
            self.assertEqual(returned["loader"]["slots"], inventory["registered_slots"])
            self.assertFalse(returned["loader"]["uncertain"])
            self.assertEqual(fixture.connection.info().active, 0)
            self.assertEqual(
                (await command("end", "finish"))["last_frame"], corrected["frame"]
            )
            for _ in range(200):
                latest = (await client.request("/api/runs"))["runs"][0]
                if latest["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(latest["status"], "complete")

            # A different session loads the slide again and finds an etched ring in
            # the camera preview, using only the saved calibration for its correction.
            previous = rid
            rid = (
                await client.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        backend="installed",
                        cassette=True,
                        goal="Return the etched ring to image column 90, row 98 using the previous session's stage calibration.",
                    ),
                )
            )["run"]["id"]
            recalled = (await command("old-map", "recall", topic="stage.registration"))[
                "observations"
            ]
            self.assertEqual(recalled[0]["run_id"], previous)
            tick = (await command("reload-inventory", "inventory"))["loader"]["tick"]
            motion = asyncio.create_task(
                command(
                    "load",
                    "transfer",
                    direction="load",
                    slide_id="gauge",
                    slot_number=2,
                    expected_tick=tick,
                )
            )
            await plant.sensors_for_transfer(True, slot=2)
            loaded = await motion
            await probe("new-start")
            observed = await probe("new-offset", 10, 10)

            def ring_center(frame_key, frame):
                # Match the dark inner annulus against the adjacent clear glass.
                # Use the actual MCP image when running through the stdio client.
                if frame_key in previews:
                    image = previews[frame_key]
                else:
                    with Image.open(root / "runs" / rid / frame["frame"]) as im:
                        image = np.array(im)
                yy, xx = np.indices(image.shape)
                best = (-np.inf, None)
                for cy in np.arange(90.0, 110.0, 0.5):
                    for cx in np.arange(80.0, 99.0, 0.5):
                        radius = (xx - cx) ** 2 + (yy - cy) ** 2
                        score = (
                            image[
                                (radius < 36) | ((radius > 225) & (radius < 324))
                            ].mean()
                            - image[(radius > 64) & (radius < 196)].mean()
                        )
                        if score > best[0]:
                            best = (score, np.array([cx, cy]))
                self.assertGreater(best[0], 50)
                return best[1]

            goal_px = np.array([90.0, 98.0])
            seen = ring_center("new-offset", observed)
            requested = goal_px - seen
            self.assertGreater(np.linalg.norm(requested), 4)
            plan = (
                await command(
                    "center-feature",
                    "plan_stage_shift",
                    registration_run=previous,
                    registration_key="learn-stage",
                    frame_keys=refs[-2:],
                    delta_x_px=float(requested[0]),
                    delta_y_px=float(requested[1]),
                )
            )["stage_plan"]
            centered = await probe("new-centered", *plan["relative_pulses"])
            landed = ring_center("new-centered", centered)
            self.assertLessEqual(np.linalg.norm(landed - goal_px), 1.0)
            proof = (
                await command(
                    "check-landing",
                    "verify_stage_shift",
                    plan_key="center-feature",
                    observed_frame_key="new-centered",
                )
            )["stage_result"]
            self.assertEqual(proof["status"], "verified")
            note = f"Etched ring moved from {seen.tolist()} to {landed.tolist()} px for the target {goal_px.tolist()} px."
            await command(
                "ring-result",
                "remember",
                topic="gauge.ring_position",
                note=note,
                evidence_keys=["new-offset", "new-centered", "check-landing"],
            )
            # Fixed exposure and the lamp's qualified end stop cannot produce 95% in this field.
            unavailable = (await command(
                "outside-lamp-range", "adjust_illumination", target_fraction=.95, tolerance_fraction=.015
            ))["illumination"]
            self.assertEqual(unavailable["status"], "inconclusive")
            self.assertEqual(unavailable["final_brightness_pct"], 100)
            self.assertTrue(all(m["result"]["vm_off_mv"] < 1000 for m in unavailable["moves"]))
            retained = (await command("last-confirmed-lamp", "recall", topic="illumination.field"))["observations"]
            self.assertEqual(len(retained), 1)
            self.assertEqual(retained[0]["run_id"], previous)
            motion = asyncio.create_task(
                command(
                    "put-back",
                    "transfer",
                    direction="return",
                    slide_id="gauge",
                    slot_number=2,
                    expected_tick=loaded["loader"]["tick"],
                )
            )
            await plant.sensors_for_transfer(False, slot=2)
            self.assertEqual(
                (await motion)["loader"]["slots"], inventory["registered_slots"]
            )
            # Remove the seat during the SDK's native exposure. The camera service
            # still owns its raw artifact; no microscope preview is accepted.
            interrupt_optical_exposure = True
            published_before = set((root / "runs" / rid / "frames").glob("*.png"))
            if external:
                fault = await external.call_tool(
                    "capture",
                    {
                        "run_id": rid,
                        "key": "broken-seat",
                        "reason": "Check loss of the seated objective during integration.",
                    },
                )
                self.assertTrue(fault.isError)
                self.assertFalse(any(block.type == "image" for block in fault.content))
            else:
                with self.assertRaisesRegex(ValueError, "quarantined"):
                    await client.command(
                        rid,
                        "broken-seat",
                        "capture",
                        "Check the seat during integration.",
                    )
            self.assertEqual(
                set((root / "runs" / rid / "frames").glob("*.png")), published_before
            )
            (quarantined,) = (root / "runs" / rid / "quarantine").glob("*.json")
            rejected = json.loads(quarantined.read_text())
            self.assertEqual(rejected["state"]["status"], "quarantined")
            self.assertTrue(
                (
                    root / "camera" / "frames" / rejected["frame_id"] / "sensor.raw"
                ).is_file()
            )
            last = (await command("read-quarantine", "read"))["state"]
            self.assertEqual(last["objective_reader"]["status"], "quarantined")
            self.assertNotIn("objective", last["referenced_settings"])
            if review_dir := os.environ.get("TRIACT_OBJECTIVE_REVIEW"):
                import shutil

                dest = Path(review_dir)
                dest.mkdir(parents=True, exist_ok=False)
                for name, src in {
                    "commissioned-barrels.json": root
                    / "optical-registration"
                    / "registration.json",
                    "accepted-frame.json": root
                    / "runs"
                    / previous
                    / "raw"
                    / (snap["frame_id"] + ".json"),
                    "accepted-preview.png": root / "runs" / previous / snap["frame"],
                    "accepted-sensor.raw": root
                    / "camera"
                    / "frames"
                    / snap["frame_id"]
                    / "sensor.raw",
                    "quarantined-exposure.json": quarantined,
                }.items():
                    shutil.copyfile(src, dest / name)
            interrupt_optical_exposure = False
            await command("end", "finish")
            for _ in range(200):
                if (await client.request("/api/runs"))["runs"][0][
                    "status"
                ] == "complete":
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(
                (await client.request("/api/runs"))["runs"][0]["status"], "complete"
            )
