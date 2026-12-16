"""End-to-end stage waypoint after a real drop-out in the compiled controller fixture."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
import json
import math
import os
from pathlib import Path
from unittest.mock import patch
import shutil
import sys
import tempfile
import unittest

from .gauge_experiment import call
from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from .test_stage_metrology import mount
from .test_stage_recovery import MarkedSlide
from triAct.firmware.hub.load_fixture import plant_snapshot
from triAct.firmware.stage_navigation import StageNavigation, bindings
from triAct.firmware.test_gateway_play import LOAD
from triAct.stage_datum.travel import fixture_receipt, receipt_digest


async def navigation_setup(stack, root, field, axes, commissions, loader):
    options = await mount(stack, root, field, {"axes": axes})
    scope = "fixture-parked-loader-and-fitted-barrels"
    ids = bindings(
        options["stage_metrology"], {c.axis: c for c in commissions}, loader, scope
    )
    approved = fixture_receipt(ids)
    digest = receipt_digest(approved)
    config = {
        **options,
        "clearance_id": scope,
        "travel_receipt": approved,
        "travel_sha256": digest,
    }
    navigation = StageNavigation(
        config, commissions, loader, root / "step-proofs", simulated=True
    )
    from triAct.loader.stage_dock import Guard, fixture_receipt as dock_fixture, digest as dock_digest
    profile=dock_fixture(navigation)
    navigation.exchange_dock=Guard(navigation,field.rack.dock,profile,dock_digest(profile))
    return navigation, {**options, "stage_travel_sha256": digest, "loader_dock_sha256":dock_digest(profile)}


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class MetricPosition(unittest.IsolatedAsyncioTestCase):
    async def test_operator_interrupts_then_agent_reaches_xy(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            load = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, _, run, origin = await installed_field(
                stack,
                root,
                drive_loads={3: load, 4: load},
                clutch_axes=(3, 4),
                optical_plant=MarkedSlide,
                load_slide=True,
                stage_navigation_setup=navigation_setup,
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            pipes = await stack.enter_async_context(
                stdio_client(params, errlog=stack.enter_context(open(os.devnull, "w")))
            )
            agent = await stack.enter_async_context(ClientSession(*pipes))
            await agent.initialize()

            async def command(name, key, **args):
                return await call(
                    agent,
                    name,
                    run_id=run,
                    key=key,
                    reason="Position the stage from independent measurements.",
                    **args,
                )

            rack = field.rack

            def emitted(i):
                return plant_snapshot(rack.plants[i])["emitted_steps"]

            goal = dict(x_mm=0.10, y_mm=-0.65, tolerance_mm=0.35)
            with self.assertRaisesRegex(RuntimeError, "outside the qualified"):
                await command("position_stage", "outside", **{**goal, "y_mm": -17})
            self.assertEqual(emitted(3) + emitted(4), 0)
            active = asyncio.create_task(
                command("drive_pod", "interrupted", axis="AX03", pulses=70)
            )
            try:
                async with asyncio.timeout(6):
                    while emitted(3) < 4:
                        if active.done():
                            self.fail(str(await active))
                        await asyncio.sleep(0.001)
                rack.set_clutch(3, "released")
                with self.assertRaises(RuntimeError):
                    await active
            finally:
                active.cancel()
                await asyncio.gather(active, return_exceptions=True)
            rack.set_clutch(3, "released", hand_pulses=30)
            await asyncio.sleep(0.035)
            rack.set_clutch(3, "engaged")
            await asyncio.sleep(0.04)
            interrupted = rack.connection.port(3).read()
            self.assertEqual(interrupted.fault, 6)
            self.assertEqual(interrupted.vm_mv, 0)
            before = field.physical_xy()
            prior = [emitted(i) for i in (3, 4)]
            previous_run = run
            previous = await call(
                agent, "recover_command", run_id=previous_run, key="interrupted"
            )
            self.assertEqual(previous["command"]["state"], "outcome_unknown")
            run = (
                await call(
                    agent,
                    "open_session",
                    goal="Recover stage control and position the slide carriage.",
                    backend="installed",
                    cassette=True,
                )
            )["id"]
            data = (await command("position_stage", "recover-and-place", **goal))[
                "stage_position"
            ]
            actual = field.physical_xy()
            self.assertLessEqual(
                math.dist((goal["x_mm"], goal["y_mm"]), actual), goal["tolerance_mm"]
            )
            self.assertLessEqual(
                data["error_mm"] + data["uncertainty_mm"], goal["tolerance_mm"]
            )
            self.assertTrue(
                all(
                    0 < abs(step["pulses"]) <= 8
                    for step in data["steps"]
                    if step["pulses"]
                )
            )
            self.assertIn(
                "measured-phase jog",
                {s["mode"] for s in data["steps"] if s["axis"] == "AX03"},
            )
            self.assertIn(
                "retained reference",
                {s["mode"] for s in data["steps"] if s["axis"] == "AX04"},
            )
            self.assertEqual(
                sum(emitted(i) for i in (3, 4)) - sum(prior), data["pulses_issued"]
            )
            self.assertEqual(
                (await command("position_stage", "recover-and-place", **goal))[
                    "stage_position"
                ],
                data,
            )
            self.assertEqual(
                sum(emitted(i) for i in (3, 4)) - sum(prior), data["pulses_issued"]
            )
            self.assertEqual(rack.connection.info().active, 0)
            pose = (
                await command("measure_stage_datum", "final-metrology", axis="AX03")
            )["stage_datum"]
            self.assertFalse(pose["spindles_after"]["AX03"]["reference_valid"])
            self.assertTrue(pose["spindles_after"]["AX04"]["reference_valid"])
            self.assertEqual(
                pose["phase_index"], plant_snapshot(rack.plants[3])["rotor_pulses"] % 32
            )
            frame = await command(
                "capture", "specimen-at-waypoint", at_stage_key="recover-and-place"
            )
            self.assertEqual(
                frame["carriage_location"]["position_key"], "recover-and-place"
            )
            self.assertEqual(
                frame["carriage_location"]["scope"]["custody"]["stage"],
                "ruled-reference",
            )
            self.assertNotIn("stage_reference", frame)
            region = await call(
                agent,
                "inspect_specimen_region",
                run_id=run,
                frame_id=frame["frame_id"],
                source_sha256=frame["pixel_sha256"],
                x=48,
                y=48,
                width=32,
                height=32,
            )
            self.assertGreater(region["max_count"], region["min_count"])
            self.assertEqual(region["source_sha256"], frame["pixel_sha256"])
            memory = await command(
                "remember_observation",
                "remember-waypoint",
                topic="stage.recovery",
                note="Independent stage and camera measurements locate the ruled glass after motor recovery.",
                evidence_keys=["recover-and-place", "specimen-at-waypoint"],
            )
            self.assertEqual(
                sum(emitted(i) for i in (3, 4)) - sum(prior), data["pulses_issued"]
            )
            rack.set_clutch(3, "released", hand_pulses=50)
            await asyncio.sleep(0.035)
            rack.set_clutch(3, "engaged")
            await asyncio.sleep(0.035)
            with self.assertRaisesRegex(RuntimeError, "inside the selected waypoint"):
                await command(
                    "capture", "displaced-specimen", at_stage_key="recover-and-place"
                )
            if out := os.getenv("TRIACT_STAGE_NAV_REVIEW"):
                out = Path(out)
                out.mkdir(parents=True, exist_ok=True)
                record = dict(
                    evidence="compiled nine-pod bench, projected marker camera and native dual-Hall bridges",
                    actual_xy_before_mm=before,
                    actual_xy_after_mm=actual,
                    interrupted_fault=interrupted.fault,
                    pulses_before=prior,
                    pulses_after=[emitted(i) for i in (3, 4)],
                    waypoint=data,
                    final_datum=pose,
                    specimen_frame=frame["frame_id"],
                    specimen_sha256=frame["pixel_sha256"],
                    specimen_location=frame["carriage_location"],
                    memory=memory,
                    region=region,
                )
                (out / "waypoint.json").write_text(json.dumps(record, indent=2) + "\n")
                shutil.make_archive(str(out / "run"), "zip", root / "runs", run)
                shutil.make_archive(
                    str(out / "interrupted"), "zip", root / "runs", previous_run
                )
                if browser_bin := os.getenv("TRIACT_CHROMIUM"):
                    from playwright.async_api import async_playwright

                    async with async_playwright() as playwright:
                        browser = await playwright.chromium.launch(
                            executable_path=browser_bin, args=["--no-sandbox"]
                        )
                        try:
                            page = await browser.new_page(
                                viewport={"width": 1440, "height": 1000}
                            )
                            await page.goto(f"{origin}/#run/{run}")
                            for caption, label, expected, name in (
                                (
                                    "Distance from target",
                                    "Final position",
                                    data["final"],
                                    "waypoint",
                                ),
                                (
                                    "Specimen at X",
                                    "After specimen exposure",
                                    frame["carriage_location"]["after"]["stage"],
                                    "specimen",
                                ),
                            ):
                                card = (
                                    page.locator("article")
                                    .filter(has_text=caption)
                                    .first
                                )
                                link = card.get_by_role("link", name=label, exact=True)
                                await link.wait_for()
                                self.assertTrue(
                                    (await link.get_attribute("href")).endswith(
                                        f"/{expected['sample_sha256']}/second.jpg"
                                    )
                                )
                                await card.screenshot(path=str(out / f"{name}.png"))
                                async with page.expect_popup() as opened:
                                    await link.click()
                                exposure = await opened.value
                                await exposure.wait_for_load_state()
                                self.assertGreater(
                                    await exposure.locator("img").evaluate(
                                        "(img) => img.naturalWidth"
                                    ),
                                    0,
                                )
                                await exposure.close()
                        finally:
                            await browser.close()

    async def test_missing_final_location_quarantines_acquired_specimen(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            load = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, http, run, _ = await installed_field(
                stack,
                root,
                drive_loads={3: load, 4: load},
                clutch_axes=(3, 4),
                optical_plant=MarkedSlide,
                load_slide=True,
                stage_navigation_setup=navigation_setup,
            )
            await http.command(
                run,
                "here",
                "position_stage",
                "Locate the carriage at rest.",
                x_mm=0.0,
                y_mm=0.0,
                tolerance_mm=0.35,
            )
            camera = field.datum_camera
            acquire = camera.measure
            samples = 0

            def disconnect_after_first(challenge):
                nonlocal samples
                samples += 1
                if samples > 1:
                    raise OSError("Final carriage camera disconnected")
                return acquire(challenge)

            with patch.object(camera, "measure", disconnect_after_first):
                with self.assertRaisesRegex(ValueError, "exposure quarantined"):
                    await http.command(
                        run,
                        "sample",
                        "capture",
                        "Record a located exposure.",
                        at_stage_key="here",
                    )
            self.assertEqual(samples, 2)
            directory = root / "runs" / run
            (report,) = (directory / "quarantine").glob("*.json")
            receipt = json.loads(report.read_text())
            self.assertEqual(receipt["position_key"], "here")
            self.assertIsNone(receipt["carriage_after"])
            self.assertEqual(receipt["state"]["status"], "quarantined")
            self.assertTrue((root / "camera" / "frames" / receipt["frame_id"]).is_dir())
            self.assertFalse(
                (directory / "raw" / (receipt["frame_id"] + ".npy")).exists()
            )

    async def test_slipping_knob_stops_after_unresolved_photographs(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            load = replace(
                LOAD, period_ms=4, upstream_backlash_pulses=1, backlash_pulses=2
            )
            slipping = replace(load, grip_at_spindle_mNm=0.03)
            field, _, http, run, _ = await installed_field(
                stack,
                root,
                drive_loads={3: slipping, 4: load},
                clutch_axes=(3, 4),
                load_slide=False,
                stage_navigation_setup=navigation_setup,
            )
            args = dict(x_mm=3.0, y_mm=0.0, tolerance_mm=0.35)
            with self.assertRaisesRegex(
                ValueError, "without a camera-resolved advance"
            ):
                await http.command(
                    run,
                    "slip",
                    "position_stage",
                    "Verify actual carriage displacement.",
                    **args,
                )
            actual = plant_snapshot(field.rack.plants[3])
            self.assertEqual(actual["knob_pulses"], 0)
            self.assertGreater(actual["slipped_steps"], 0)
            self.assertLessEqual(actual["emitted_steps"], 24)
            self.assertEqual(field.rack.connection.port(3).read().vm_mv, 0)
            self.assertEqual(field.rack.connection.info().active, 0)
            if out := os.getenv("TRIACT_STAGE_NAV_REVIEW"):
                output = Path(out)
                output.mkdir(exist_ok=True, parents=True)
                (output / "slip.json").write_text(
                    json.dumps(
                        dict(
                            source="native fixture",
                            goal=args,
                            plant=actual,
                            physical_xy_mm=field.physical_xy(),
                            vm_off_mv=0,
                            active_port=0,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
