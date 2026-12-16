"""Independent carriage and rotor acquisition through the installed MCP console."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict, replace
import hashlib
import io
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import time
import unittest
from urllib.request import urlopen
from zipfile import ZipFile

from .gauge_experiment import call
from .stage_metrology import unpack
from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from triAct.firmware.hub.load_fixture import plant_snapshot
from triAct.firmware.test_gateway_play import LOAD
from triAct.rotor_reader.endpoint import build_server as rotor_server
from triAct.rotor_reader.fixture import native_reader
from triAct.stage_datum.endpoint import build_server as stage_server
from triAct.stage_datum.fixture import Fixture, profile
from triAct.stage_datum.reader import Reader

# Independent fixture scale in millimetres per unit of physical knob travel.
# This constant enters image synthesis only. The instrument never receives it.
SCALE = (0.05, -0.0625)


async def mount(st, root, field, config):
    rack = field.rack

    def plant(number):
        return plant_snapshot(rack.plants[number])

    def xy():
        xy = tuple(plant(i)["knob_pulses"] * scale for i, scale in zip((3, 4), SCALE))
        return rack.dock.xy(*xy) if rack.dock is not None else xy

    async def listen(server, name):
        endpoint = "unix:" + str(root / (name + ".sock"))
        st.push_async_callback(server.close)
        listener = await server.listen(endpoint)
        st.push_async_callback(listener.close)
        return endpoint

    optics = profile()
    acquisition = Fixture(optics, xy, seed=187)
    camera = Reader(acquisition, root / "datum")
    stage = dict(
        endpoint=await listen(stage_server(camera, root / "datum-port"), "datum"),
        reader_uid=camera.uid,
        mount_id=optics["mount_id"],
        calibration_id=camera.calibration_id,
        samples=str(camera.samples),
    )
    rotors = {}
    field.physical_xy = xy
    field.datum_camera = camera
    for number in (3, 4):
        axis = f"AX{number:02}"

        def angle(n=number):
            return plant(n)["rotor_pulses"] * 2.25

        reader = st.enter_context(
            native_reader(
                root / "bridges", angle, axis=axis, pod_uid=config["axes"][axis]["uid"]
            )
        )
        cal = reader.calibration
        # Installation pins a real reply from this specific bridge boot.
        witness = await asyncio.to_thread(reader.observe, secrets.token_hex(16))
        rotors[axis] = dict(
            endpoint=await listen(rotor_server(reader, root / "rotors"), axis),
            reader_boot=witness["reader_boot"],
            head_uid=cal.head_uid,
            mount_id=cal.mount_id,
            reader_uid=cal.reader_uid,
            calibration_id=cal.calibration_id,
            calibration_digest=cal.digest,
            calibration=asdict(cal),
        )
    return {"stage_metrology": dict(stage=stage, rotors=rotors)}


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class InstalledDatum(unittest.IsolatedAsyncioTestCase):
    async def test_empty_stage_manual_offset_rotor_and_originals(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            # Backlash here is downstream of the encoder. A different physical
            # coordinate for the rotor and the observer is observable in this run.
            load = replace(LOAD, backlash_pulses=6, upstream_backlash_pulses=0)
            field, _, _, run, origin = await installed_field(
                st,
                root,
                instrument_options=mount,
                drive_loads={3: load, 4: load},
                clutch_axes=(3, 4),
                load_slide=False,
            )
            rack = field.rack
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            pipes = await st.enter_async_context(
                stdio_client(params, errlog=st.enter_context(open(os.devnull, "w")))
            )
            agent = await st.enter_async_context(ClientSession(*pipes))
            await agent.initialize()

            async def command(tool, key, **params):
                return await call(
                    agent,
                    tool,
                    run_id=run,
                    key=key,
                    reason="Measure the unoccupied stage in millimetres.",
                    **params,
                )

            async def datum(key, axis=None):
                result = await command(
                    "measure_stage_datum", key, **({"axis": axis} if axis else {})
                )
                return result["stage_datum"]

            first = await datum("zero", "AX03")
            self.assertEqual(first["phase_index"], 0)
            self.assertLessEqual(
                math.dist((first["x_mm"], first["y_mm"]), (0, 0)),
                first["uncertainty_mm"],
            )
            await command("drive_pod", "forward", axis="AX03", pulses=16)
            rack.set_clutch(3, "released")
            await asyncio.sleep(0.04)
            rack.set_clutch(3, "released", hand_pulses=40)
            await asyncio.sleep(0.04)
            rack.set_clutch(3, "engaged")
            await asyncio.sleep(0.04)
            physics = plant_snapshot(rack.plants[3])
            self.assertEqual(physics["rotor_pulses"], 16)
            self.assertNotEqual(physics["rotor_pulses"], physics["knob_pulses"])
            later = await datum("after-hand", "AX03")
            actual = field.physical_xy()
            self.assertLessEqual(
                math.dist((later["x_mm"], later["y_mm"]), actual),
                later["uncertainty_mm"],
            )
            self.assertGreater(later["x_mm"] - first["x_mm"], 1.75)
            self.assertEqual(later["phase_index"], 16)
            self.assertFalse(later["spindles_after"]["AX03"]["reference_valid"])
            self.assertEqual(
                [s["phase_index"] for s in later["rotor_samples"]], [16, 16]
            )
            self.assertEqual(len({s["challenge"] for s in later["rotor_samples"]}), 2)
            self.assertEqual((await datum("after-hand", "AX03")), later)
            y = await datum("observe-y", "AX04")
            self.assertEqual(y["phase_index"], 0)
            self.assertNotEqual(
                y["rotor_samples"][0]["head_uid"], later["rotor_samples"][0]["head_uid"]
            )
            xy = await datum("carriage-only")
            self.assertIsNone(xy["phase_index"])
            self.assertEqual(xy["rotor_samples"], [])
            with self.assertRaises(RuntimeError):
                await command("drive_pod", "unregistered", axis="AX03", pulses=1)
            self.assertEqual(
                plant_snapshot(rack.plants[3])["emitted_steps"],
                physics["emitted_steps"],
            )
            self.assertEqual(rack.connection.info().active, 0)
            folder = root / "runs" / run
            archive = folder / later["archive"]
            record, images = unpack(archive.read_bytes())
            self.assertEqual(record["sequence"], later["stage"]["sequence"])

            def download(name):
                with urlopen(
                    f"{origin}/api/runs/{run}/stage-datum/{later['stage']['sample_sha256']}/{name}",
                    timeout=5,
                ) as res:
                    self.assertEqual(res.headers["Content-Type"], "image/jpeg")
                    return res.read()

            for image, exposure in zip(images, record["exposures"], strict=True):
                self.assertEqual(hashlib.sha256(image).hexdigest(), exposure["sha256"])
                self.assertEqual(
                    await asyncio.to_thread(download, exposure["file"]), image
                )
            # A recomputed hash and internally consistent public coordinates
            # cannot substitute for the position shown in the two originals.
            original_measure = field.datum_camera.measure

            def false_coordinate(challenge):
                observed = original_measure(challenge)
                samples = field.datum_camera.samples
                data, originals = unpack(
                    (samples / (observed["sample_sha256"] + ".zip")).read_bytes()
                )
                observed["x_mm"] += 2.0
                data["x_mm"] = observed["x_mm"]
                data["measurements"][-1]["x_mm"] = observed["x_mm"]
                buffer = io.BytesIO()
                with ZipFile(buffer, "w") as pack:
                    pack.writestr("measurement.json", json.dumps(data))
                    for name, raw in zip(
                        ("first.jpg", "second.jpg"), originals, strict=True
                    ):
                        pack.writestr(name, raw)
                observed["sample_sha256"] = hashlib.sha256(
                    buffer.getvalue()
                ).hexdigest()
                (samples / (observed["sample_sha256"] + ".zip")).write_bytes(
                    buffer.getvalue()
                )
                return observed

            field.datum_camera.measure = false_coordinate
            n_archives = len(list((folder / "stage-datum").glob("*.zip")))
            with self.assertRaisesRegex(
                RuntimeError, "original exposure|optical measurement"
            ):
                await datum("incorrect-coordinates")
            self.assertEqual(
                len(list((folder / "stage-datum").glob("*.zip"))), n_archives
            )
            field.datum_camera.measure = original_measure
            # Move and re-seat a clutch between the two camera buffers, even if
            # both rotor samples and the net output coordinate remain identical.
            original = field.datum_camera.acquisition.capture

            def disturbed(issued):
                rack.set_clutch(4, "released")
                time.sleep(0.035)
                rack.set_clutch(4, "engaged")
                return original(issued)

            field.datum_camera.acquisition.capture = disturbed
            with self.assertRaisesRegex(RuntimeError, "AX04 changed"):
                await datum("changed-clutch", "AX03")
            if out := os.getenv("TRIACT_STAGE_DATUM_REVIEW"):
                target = Path(out)
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(archive, target / "after-hand.zip")
                (target / "installed.json").write_text(
                    json.dumps(
                        dict(
                            evidence="compiled controller and projected camera fixture",
                            actual_xy_mm=actual,
                            first=first,
                            after_hand=later,
                            other_axis=y,
                            carriage_only=xy,
                            mechanics=physics,
                            additional_pulses_after_manual=0,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                if browser_bin := os.getenv("TRIACT_CHROMIUM"):
                    from playwright.async_api import async_playwright

                    async with async_playwright() as playwright:
                        browser = await playwright.chromium.launch(
                            executable_path=browser_bin, args=["--no-sandbox"]
                        )
                        try:
                            page = await browser.new_page(
                                viewport={"width": 1400, "height": 950}
                            )
                            await page.goto(f"{origin}/#run/{run}")
                            link = page.locator(
                                'a[href$="'
                                + later["stage"]["sample_sha256"]
                                + '/first.jpg"]'
                            )
                            await link.wait_for()
                            await link.scroll_into_view_if_needed()
                            await link.locator("xpath=ancestor::article").screenshot(
                                path=str(target / "console-measurement.png")
                            )
                            async with page.expect_popup() as opened:
                                await link.click()
                            exposure = await opened.value
                            await exposure.wait_for_load_state()
                            self.assertEqual(
                                await exposure.locator("img").evaluate(
                                    "(img) => img.naturalWidth"
                                ),
                                record["exposures"][0]["width"],
                            )
                        finally:
                            await browser.close()
