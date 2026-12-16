"""External MCP through native loader, real material QR image planes and a second cassette enrollment."""

import asyncio
import base64
from contextlib import AsyncExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from PIL import Image
from triAct.loader.identity.codes import decode
from triAct.loader.identity.collector import uidkey
from triAct.loader.identity.fixture import MATERIAL, REVIEW
from .test_slide_identity import installed_label_fixture, ClientSession

if ClientSession:
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client


async def transfer_contacts(handoff, steps, call, *, allow_error=False):
    async def contacts():
        for load, slot in steps:
            await handoff(load, slot)

    plant = asyncio.create_task(contacts())
    try:
        result = await call
        if getattr(result, "isError", False) and not allow_error:
            raise AssertionError(str(result.content[0])[:800])
        await plant
        return result
    finally:
        plant.cancel()
        await asyncio.gather(plant, return_exceptions=True)


async def open_run(api):
    result = await api.request(
        "/api/runs",
        dict(
            source="agent",
            goal="Find the marked glass reference.",
            backend="installed",
            cassette=True,
        ),
    )
    return result["run"]["id"]


class SlideSelection(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        ClientSession, "Install the optional MCP dependency to exercise real stdio"
    )
    async def test_exchanged_marks_bounded_absence_replay_and_unreadable_stop(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            glass = list(MATERIAL)
            glass[1], glass[3] = glass[3], glass[1]
            label, hand, physical, _, api, origin = await installed_label_fixture(
                st, root, glass, registration_id="second enrollment after cassette exchange"
            )
            folder = Path(label["audit_state_dir"]) / uidkey(label["scope_id"], label["station_id"])
            folder.mkdir(parents=True)
            # Published, previously completed six-shelf scan with unmodified raw cameras.
            with ZipFile(REVIEW / "native-cassette.zip") as archive:
                (folder / "prior-audit.json").write_bytes(archive.read("audit.json"))
            prior = json.loads((folder / "prior-audit.json").read_text())
            target = MATERIAL[3]
            self.assertEqual(prior["mapped_slots"]["4"]["slide_uid"], target)
            self.assertNotEqual(prior["registration_id"], label["registration_id"])
            rid = await open_run(api)
            args = StdioServerParameters(
                command=sys.executable, args=["-m", "triAct.console.agent_stdio", "--url", origin]
            )
            log = st.enter_context(open(os.devnull, "w"))
            chan = await st.enter_async_context(stdio_client(args, errlog=log))
            mcp = await st.enter_async_context(ClientSession(*chan))
            await mcp.initialize()
            reason = "Load the etched reference bearing the requested glass mark."

            async def search(uid, key):
                return await mcp.call_tool(
                    "find_and_load_slide", dict(run_id=rid, key=key, reason=reason, slide_uid=uid)
                )

            steps = [(True, 4), (False, 4), (True, 1), (False, 1), (True, 2)]
            got = await transfer_contacts(hand, steps, search(target, "exchanged"))
            result = got.structuredContent["result"]
            selected = result["slide_selection"]
            self.assertEqual(
                (
                    selected["status"],
                    selected["historical_hint"]["slot"],
                    selected["matched_slot"],
                    selected["terminal_stage_alias"],
                    selected["terminal_revision"],
                ),
                ("loaded", 4, 2, "shelf-02", 5),
            )
            self.assertEqual(
                [(x["direction"] == "load", x["slot"]) for x in selected["transfers"]], steps
            )
            self.assertEqual(
                [o["slide_uid"] for o in selected["observations"]],
                [glass[i - 1] for i in (4, 1, 2)],
            )
            self.assertEqual(selected["terminal_custody"]["selected_slot"], 2)
            self.assertEqual(selected["terminal_custody"]["slots"][1], "")
            keys, frames = set(), set()
            for w in selected["observations"]:
                self.assertEqual(w["evidence"], "fixture-pixels")
                self.assertLessEqual(w["accepted_monotonic_ns"], w["valid_until_monotonic_ns"])
                self.assertTrue(
                    all(
                        w[k] == selected[k]
                        for k in ("registration_id", "controller_boot", "custody_epoch")
                    )
                )
                keys.add(w["challenge"])
                frames.update(x["frame_id"] for x in w["source_images"])
            self.assertEqual((len(keys), len(frames)), (3, 6))
            png = base64.b64decode(next(x.data for x in got.content if x.type == "image"))
            self.assertEqual(
                decode(
                    np.array(Image.open(BytesIO(png))),
                    8,
                    [0, 0, 1, 1],
                    registration=label["corners_px"],
                )["slide_uid"],
                target,
            )
            await transfer_contacts(
                hand,
                [(False, 2)],
                api.command(
                    rid,
                    "return-2",
                    "transfer",
                    "Return the verified slide to its source.",
                    direction="return",
                    slide_id="shelf-02",
                    slot_number=2,
                    expected_tick=5,
                ),
            )
            replay = await search(target, "exchanged")
            self.assertEqual(replay.structuredContent["result"]["slide_selection"], selected)
            replay_inventory = (
                await api.command(rid, "after-replay", "inventory", "Verify no replayed movement.")
            )["loader"]
            self.assertEqual((replay_inventory["revision"], replay_inventory["stage"]), (6, ""))
            self.assertTrue((await search(MATERIAL[0], "exchanged")).isError)
            absent = await transfer_contacts(
                hand,
                [(v, i) for i in range(1, 7) for v in (True, False)],
                search("00000001", "absent"),
            )
            miss = absent.structuredContent["result"]["slide_selection"]
            self.assertEqual(
                (miss["status"], miss["terminal_revision"], miss["terminal_stage_alias"]),
                ("not_found", 18, ""),
            )
            self.assertEqual([o["source_slot"] for o in miss["observations"]], list(range(1, 7)))
            self.assertEqual(len(miss["transfers"]), 12)
            self.assertFalse(any(x.type == "image" for x in absent.content))
            recalled = (
                await api.command(
                    rid,
                    "history",
                    "recall",
                    "Read historical material receipts.",
                    topic="slide.search",
                )
            )["observations"]
            self.assertEqual(
                {r["evidence"][0]["status"] for r in recalled}, {"loaded", "not_found"}
            )
            # A temporarily obscured first mark is mapped to blank pixels by the fixture camera.
            physical["obscured"] = True
            attempt = await transfer_contacts(
                hand, [(True, 1)], search("00000002", "obscured"), allow_error=True
            )
            self.assertTrue(attempt.isError)
            self.assertIn("contrast", str(attempt.content))
            inv = (
                await api.command(
                    rid, "seated", "inventory", "Inspect custody after the unreadable mark."
                )
            )["loader"]
            self.assertEqual((inv["revision"], inv["stage"]), (19, "shelf-01"))
            self.assertTrue((await search("00000002", "refuse-again")).isError)
            self.assertEqual(json.loads((folder / "pending.json").read_text())["mode"], "identify")
            run_dir = next((root / "runs").rglob("events.jsonl")).parent
            source = selected["observations"][-1]["source_images"][0]["frame"]
            self.assertEqual((run_dir / source).read_bytes(), png)
            export = os.environ.get("TRIACT_SELECTION_PROOF")
            if export:
                with ZipFile(export, "w", ZIP_DEFLATED) as out:
                    out.writestr(
                        "optical-registration.json",
                        json.dumps(
                            {
                                k: label[k]
                                for k in (
                                    "corners_px",
                                    "shape",
                                    "position_tolerance_px",
                                    "qualification_id",
                                    "station_id",
                                    "fixture",
                                )
                            },
                            indent=2,
                        )
                        + "\n",
                    )
                    out.writestr("selection.json", json.dumps(selected, indent=2) + "\n")
                    out.writestr("absent.json", json.dumps(miss, indent=2) + "\n")
                    out.writestr(
                        "historical-hint.json",
                        json.dumps(prior["mapped_slots"]["4"], indent=2) + "\n",
                    )
                    out.writestr(
                        "replay-custody.json",
                        json.dumps(
                            dict(
                                replayed_revision=selected["terminal_revision"],
                                current_revision=replay_inventory["revision"],
                                current_stage=replay_inventory["stage"],
                            ),
                            indent=2,
                        )
                        + "\n",
                    )
                    out.writestr("unreadable.json", json.dumps(inv, indent=2) + "\n")
                    for r in (selected, miss):
                        for o in r["observations"]:
                            for f in o["source_images"]:
                                out.write(run_dir / f["frame"], f["frame"])
                    out.write(run_dir / "events.jsonl", "events.jsonl")
            await api.command(rid, "ended", "finish", "Completed fixture qualification.")

    async def test_duplicate_mark_stops_with_second_glass_seated(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            material = [MATERIAL[0], MATERIAL[0], *MATERIAL[2:]]
            label, hand, _, _, api, _ = await installed_label_fixture(st, root, material)
            rid = await open_run(api)

            async def expected_duplicate():
                with self.assertRaisesRegex(ValueError, "same printed UID"):
                    await api.command(
                        rid,
                        "duplicate",
                        "find_and_load_slide",
                        "Look for the requested glass.",
                        slide_uid="00000001",
                    )

            await transfer_contacts(hand, [(True, 1), (False, 1), (True, 2)], expected_duplicate())
            inv = (
                await api.command(
                    rid, "duplicate-custody", "inventory", "Inspect the second glass."
                )
            )["loader"]
            self.assertEqual((inv["stage"], inv["revision"]), ("shelf-02", 3))
            folder = Path(label["audit_state_dir"]) / uidkey(label["scope_id"], label["station_id"])
            record = json.loads(next(folder.glob("find-*.json")).read_text())
            self.assertEqual(record["status"], "quarantined")
            self.assertEqual(
                [o["slide_uid"] for o in record["observations"]], [MATERIAL[0], MATERIAL[0]]
            )
            await api.command(
                rid, "close", "finish", "Inspect duplicate printed labels before reconciliation."
            )

    async def test_interrupted_native_transfer_has_no_identification_or_retry(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            label, _, _, _, api, _ = await installed_label_fixture(st, root)
            rid = await open_run(api)
            task = asyncio.create_task(
                api.command(
                    rid,
                    "trip",
                    "find_and_load_slide",
                    "Find a marked dry slide.",
                    slide_uid=MATERIAL[0],
                )
            )
            try:
                async with asyncio.timeout(30):
                    while not (
                        (root / "outputs").exists()
                        and (root / "outputs").read_text().split()[:1] == ["3"]
                    ):
                        if task.done():
                            await task
                        await asyncio.sleep(0.005)
                await api.request(api.path(rid) + "/stop", {})
                with self.assertRaises((RuntimeError, ValueError)):
                    await task
                folder = Path(label["audit_state_dir"]) / uidkey(
                    label["scope_id"], label["station_id"]
                )
                async with asyncio.timeout(10):
                    while not any(
                        json.loads(p.read_text())["status"] == "quarantined"
                        for p in folder.glob("find-*.json")
                    ):
                        await asyncio.sleep(0.05)
                record = json.loads(next(folder.glob("find-*.json")).read_text())
                self.assertEqual((record["transfers"], record["observations"]), ([], []))
                self.assertEqual(json.loads((folder / "pending.json").read_text())["mode"], "load")
                self.assertFalse(list((root / "camera/frames").glob("*/sensor.raw")))
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
