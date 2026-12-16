"""An external agent can inspect and remember a new camera frame after manual slide-selector movement."""

import asyncio
import base64
from contextlib import AsyncExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image
from triAct.console.agent_stdio import LocalConsole

from .installed_checkout import fitted_bench, sha


class ControlImageSession(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_selector_image_after_manual_movement(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            field, samples, calibration, rid, url = await fitted_bench(
                stack,
                root,
                goal="Inspect the selector after manual use and retain its position evidence.",
            )
            config = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", url],
            )
            log = stack.enter_context(open(os.devnull, "w"))
            rx, tx = await stack.enter_async_context(stdio_client(config, errlog=log))
            agent = await stack.enter_async_context(ClientSession(rx, tx))
            await agent.initialize()

            async def call(name, key, reason, **kw):
                arguments = (
                    {"summary": reason}
                    if name == "finish_session"
                    else {"reason": reason}
                )
                result = await agent.call_tool(
                    name, dict(run_id=rid, key=key, **arguments, **kw)
                )
                self.assertFalse(result.isError, str(result.content[0])[:460])
                return result.structuredContent["result"], result.content

            initial, _ = await call(
                "read_pose", "initial", "Read the stationary selector."
            )
            self.assertTrue(initial["state"]["distal_reader"]["beam_path"]["eligible"])
            await call(
                "capture",
                "reference",
                "Record the reference field before changing the selector.",
            )
            field.detached["beam_path"] = 0.65
            args = (
                "read_control_image",
                "selector",
                "Inspect the selector rod and its stationary marks.",
            )
            read, images = await call(*args, control="beam_path", index=2)
            meta = read["control_image"]
            witness = read["state"]["distal_reader"]["beam_path"]
            self.assertEqual(witness["status"], "physical_shift")
            self.assertFalse(witness["eligible"])
            self.assertLessEqual(
                abs(witness["position"] - 0.65), witness["uncertainty"]
            )
            self.assertEqual(witness["calibration_id"], calibration)
            self.assertEqual(images[1].mimeType, "image/jpeg")
            jpeg = base64.b64decode(images[1].data, validate=True)
            with Image.open(BytesIO(jpeg)) as im:
                self.assertEqual(im.size, (3264, 2448))
            archive = samples / (witness["sample_sha256"] + ".zip")
            with ZipFile(archive) as z:
                self.assertEqual(jpeg, z.read("originals/frame-2.jpg"))
            self.assertEqual(meta["sha256"], sha(jpeg))
            self.assertEqual(sha(archive.read_bytes()), meta["sample_sha256"])
            repeated, image_again = await call(*args, control="beam_path", index=2)
            self.assertEqual(repeated["control_image"], meta)
            self.assertEqual(image_again[1].data, images[1].data)
            newer, _ = await call(
                "read_control_image",
                "again",
                "Observe the still-inhibited rod a second time.",
                control="beam_path",
                index=1,
            )
            new = newer["control_image"]
            self.assertNotEqual(new["sample_sha256"], meta["sample_sha256"])
            self.assertNotEqual(new["operation_id"], meta["operation_id"])
            if out := os.environ.get("TRIACT_CONTROL_IMAGE_REVIEW"):
                from playwright.async_api import async_playwright

                target = Path(out)
                target.mkdir(parents=True, exist_ok=True)
                pw = await stack.enter_async_context(async_playwright())
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("TRIACT_CHROMIUM")
                    or shutil.which("chromium")
                    or pw.chromium.executable_path,
                    args=["--no-sandbox"],
                )
                stack.push_async_callback(browser.close)
                page = await browser.new_page(viewport={"width": 1450, "height": 1000})
                await page.goto(f"{url}/#run/{rid}")
                thumb = page.locator(".control-photo img").first
                await thumb.scroll_into_view_if_needed()
                await page.wait_for_function(
                    "document.querySelector('.control-photo img')?.naturalWidth === 3264"
                )
                await page.screenshot(path=str(target / "Camera-inspection.png"))
                self.assertEqual(
                    await thumb.get_attribute("alt"), "Selector rod and its fixed marks"
                )
            note = "The factory selector moved with the motor released. Its installed drive is inhibited."
            entry, _ = await call(
                "remember_observation",
                "remember",
                "Preserve both optical observations.",
                topic="selector.manual",
                note=note,
                evidence_keys=["selector", "again"],
            )
            await call(
                "finish_session", "finish", "Finished observing the released selector."
            )
            old_run = rid
            async with asyncio.timeout(10):
                while (await LocalConsole(url).request("/api/runs"))["runs"][0][
                    "status"
                ] == "running":
                    await asyncio.sleep(0.05)
            opened = await agent.call_tool(
                "open_session",
                dict(
                    goal="Recover the prior selector observations.",
                    backend="installed",
                    cassette=True,
                ),
            )
            self.assertFalse(opened.isError, str(opened.content[0])[:300])
            rid = opened.structuredContent["run_id"]
            history, _ = await call(
                "recall_observations",
                "recall",
                "Read the instrument's retained observations.",
                topic="selector.manual",
            )
            saved = history["observations"][0]
            self.assertEqual(saved["run_id"], old_run)
            self.assertEqual(
                [e["control_image"]["sha256"] for e in saved["evidence"]],
                [meta["sha256"], new["sha256"]],
            )
            axis = field.rack.connection.port(8).read()
            self.assertFalse(axis.permit)
            self.assertEqual((axis.encoder, axis.vm_mv), (0, 0))
            if out := os.environ.get("TRIACT_CONTROL_IMAGE_REVIEW"):
                target = Path(out)
                target.mkdir(parents=True, exist_ok=True)
                (target / "Selector.jpg").write_bytes(jpeg)
                for i, m in enumerate((meta, new), 1):
                    (target / f"observation-{i}.zip").write_bytes(
                        (samples / (m["sample_sha256"] + ".zip")).read_bytes()
                    )
                (target / "receipt.json").write_text(
                    json.dumps(
                        dict(
                            source="compiled rack and simulated distal optics",
                            first_run=old_run,
                            recall_run=rid,
                            before=initial["state"]["distal_reader"]["beam_path"],
                            inspected=witness,
                            returned_jpegs=[meta, new],
                            remembered=entry["observation"],
                            recalled=saved,
                            final_encoder_edges=axis.encoder,
                            final_vm_mv=axis.vm_mv,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
