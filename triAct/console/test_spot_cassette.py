import asyncio
from contextlib import AsyncExitStack, suppress
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from triAct.camera.test_camera import Double
from triAct.loader.identity.fixture import MATERIAL
from .gauge_experiment import call
from .spot_cassette import inspect_cassette
from .test_gauge_experiment import GlassPlant
from .test_slide_identity import installed_label_fixture
from .test_spot_inspection import (
    ClientSession,
    StdioServerParameters,
    TexturedGlass,
    stdio_client,
)


class CassetteGlass(GlassPlant):
    def camera(self, physical):
        self.physical = physical
        self.surface = TexturedGlass(physical["rack"])

        def exposed(seq):
            uid = physical["landed"]
            index = MATERIAL.index(uid) if uid in MATERIAL else 0
            self.surface.glass = [(78 + index, 171), (213, 100 + index)][: index % 3]
            return self.surface(seq)

        return Double(size=(self.surface.size, self.surface.size), frame_source=exposed)


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class SixGlassInspection(unittest.IsolatedAsyncioTestCase):
    async def test_same_mark_on_two_shelves_leaves_both_identities_ambiguous(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            material = [MATERIAL[0], MATERIAL[0], *MATERIAL[2:]]
            _, handoff, physical, _, _, origin = await installed_label_fixture(
                st, root, material, configure_gauge=CassetteGlass()
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            pipes = await st.enter_async_context(
                stdio_client(params, errlog=st.enter_context(open(os.devnull, "w")))
            )
            client = await st.enter_async_context(ClientSession(*pipes))
            await client.initialize()
            session = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal="Stop attribution if two occupied shelves have the same optical mark.",
            )
            rid = session["id"]
            with self.assertRaises(ValueError):
                await inspect_cassette(client, rid, [1, 2], max_probe_pulses=0)

            async def exchange():
                for slot in (1, 2):
                    await handoff(True, slot)
                    await handoff(False, slot)

            contacts = asyncio.create_task(exchange())
            try:
                result = await asyncio.wait_for(
                    inspect_cassette(client, rid, [1, 2], max_probe_pulses=20), 100
                )
                await asyncio.wait_for(contacts, 3)
            finally:
                contacts.cancel()
                with suppress(asyncio.CancelledError):
                    await contacts
            self.assertEqual(result["status"], "duplicate_uid")
            self.assertEqual(
                [s["identity_status"] for s in result["shelves"]], ["duplicate_uid"] * 2
            )
            self.assertEqual(
                [s["returned_revision"] for s in result["shelves"]], [2, 4]
            )
            self.assertFalse(physical["landed"])
            self.assertFalse(result["stage"])
            await call(
                client,
                "finish_session",
                run_id=rid,
                key="finished",
                summary=result["summary"],
            )

    async def test_six_unknown_labels_and_different_findings_restore_the_whole_cassette(
        self,
    ):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            plant = CassetteGlass()
            # The client knows only the cassette and its shelf aliases. Change the
            # physical marks independently of the registered alias ordering.
            physical_glass = list(reversed(MATERIAL))
            _, handoff, physical, _, _, origin = await installed_label_fixture(
                st, root, physical_glass, configure_gauge=plant
            )
            cfg = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            streams = await st.enter_async_context(
                stdio_client(cfg, errlog=st.enter_context(open(os.devnull, "w")))
            )
            client = await st.enter_async_context(ClientSession(*streams))
            await client.initialize()
            session = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal="Inspect each occupied witness glass, locate the dark marks and return the cassette.",
            )
            rid = session["id"]

            async def exchange():
                for shelf in range(1, 7):
                    await handoff(True, shelf)
                    await handoff(False, shelf)

            contacts = asyncio.create_task(exchange())
            try:
                result = await asyncio.wait_for(
                    inspect_cassette(client, rid, None, max_probe_pulses=20), 180
                )
                self.assertEqual(result["status"], "returned", result["summary"])
                await asyncio.wait_for(contacts, 3)
            finally:
                contacts.cancel()
                with suppress(asyncio.CancelledError):
                    await contacts
            self.assertEqual(result["revision"], 12)
            self.assertFalse(result["stage"])
            self.assertIsNone(physical["landed"])
            self.assertEqual(plant.surface.pos(), [0, 0])
            self.assertEqual(
                [s["slide_uid"] for s in result["shelves"]], physical_glass
            )
            for shelf in result["shelves"]:
                term = shelf["inspection"]
                self.assertEqual(term["status"], "classified", term["summary"])
                labels = [m["classification"] for m in term["marks"]]
                self.assertEqual(
                    labels.count("moves_with_glass"),
                    MATERIAL.index(shelf["slide_uid"]) % 3,
                )
                self.assertEqual(labels.count("image_fixed"), 1)
            exposure_count = len(plant.surface.exposures)
            self.assertEqual(
                result, await inspect_cassette(client, rid, None, max_probe_pulses=20)
            )
            self.assertEqual(len(plant.surface.exposures), exposure_count)
            self.assertTrue(
                all(s["supplied_port"] == 0 for s in plant.surface.exposures.values())
            )
            await call(
                client,
                "finish_session",
                run_id=rid,
                key="finished",
                summary=result["summary"],
            )
            if out := os.getenv("TRIACT_BATCH_REVIEW"):
                from shutil import make_archive

                dst = Path(out)
                dst.mkdir(parents=True, exist_ok=True)
                (dst / "cassette.json").write_text(json.dumps(result, indent=2) + "\n")
                (dst / "glass-order.json").write_text(
                    json.dumps(physical_glass, indent=2) + "\n"
                )
                make_archive(
                    str(dst / "cassette-session"),
                    "zip",
                    root_dir=root / "runs",
                    base_dir=rid,
                )
