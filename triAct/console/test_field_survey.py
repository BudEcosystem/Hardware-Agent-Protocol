"""A public MCP agent visits, focuses, evaluates and independently returns to a dry field."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
from functools import partial
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from .field_survey import field_separation, select_revisit, survey
from .field_review import inspect, replay_run
from .gauge_experiment import call
from .test_field_focus import mount_field_focus, focus_count
from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from .test_metric_fields import MetricInspectionSlide
from .test_stage_position import navigation_setup
from triAct.firmware.hub.load_fixture import plant_snapshot
from triAct.firmware.test_gateway_play import LOAD


def save_archives(directory, target):
    primary = set()
    for line in (directory / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        for name in ("carriage_location", "stage_position", "stage_step"):
            if name in event:
                primary.update(re.findall(r"[a-f0-9]{64}", json.dumps(event[name])))
        primary.update(
            event.get("operation", {}).get("result", {}).get("dock_samples", [])
        )
    with (
        ZipFile(target / "session.zip", "w", compression=ZIP_DEFLATED) as session,
        ZipFile(target / "focus-carriage.zip", "w", compression=ZIP_DEFLATED) as focus,
    ):
        for file in sorted(directory.rglob("*")):
            if file.is_file():
                archive = (
                    focus
                    if file.parent.name == "stage-datum" and file.stem not in primary
                    else session
                )
                archive.write(file, file.relative_to(directory.parent))


class RecordedFieldDecision(unittest.TestCase):
    def test_actual_weak_strong_and_clean_pixels_reordered_with_last_winner(self):
        import cv2

        old_threads = cv2.getNumThreads()
        cv2.setNumThreads(1)
        self.addCleanup(cv2.setNumThreads, old_threads)
        source = Path(__file__).parent / "review/field-survey/session.zip"
        with tempfile.TemporaryDirectory() as tmp, ZipFile(source) as archive:
            (events_path,) = [
                p for p in archive.namelist() if p.endswith("/events.jsonl")
            ]
            directory = Path(tmp) / Path(events_path).parent
            events = [
                json.loads(line) for line in archive.read(events_path).splitlines()
            ]
            frames = {
                e["frame_id"]: e
                for e in events
                if e["kind"] == "frame" and e.get("carriage_location")
            }
            inputs = {f["raw_frame"] for f in frames.values()}
            inputs.update("raw/" + fid + ".json" for fid in frames)
            inputs.update(
                f["carriage_location"][when]["archive"]
                for f in frames.values()
                for when in ("before", "after")
            )
            for name in inputs:
                rel = Path(name)
                self.assertFalse(rel.is_absolute() or ".." in rel.parts)
                out = directory / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(archive.read(str(Path(events_path).parent / rel)))
            rebuilt = []
            frame_ids = []
            for event in events:
                if original := event.get("metric_field"):
                    pair = [
                        frames[record["frame_id"]] for record in original["sources"]
                    ]
                    reference = [
                        frames[k] for k in original.get("reference_sources", [])
                    ]
                    rebuilt.append(
                        inspect(
                            directory,
                            pair,
                            minimum_drop=original["minimum_drop"],
                            box=original["requested_box"],
                            reference_frames=reference,
                        )
                    )
                    frame_ids.extend(f["frame_id"] for f in pair)
            self.assertEqual(len(set(frame_ids)), 8)
            first, strongest, clean, returned = rebuilt
            self.assertEqual(select_revisit([first, strongest, clean]), (1, None))
            reordered = [clean, first, strongest]
            self.assertEqual([len(field["marks"]) for field in reordered], [0, 1, 2])
            winner, leave = select_revisit(reordered)
            self.assertEqual(winner, 2)
            self.assertIsNotNone(leave, "The final field needs a verified departure")
            departure = reordered[leave]
            self.assertGreater(field_separation(strongest, departure), 0)
            # These are the actual historical departure and return frames. Only
            # the order supplied to the software decision was rearranged.
            self.assertIs(departure, clean)
            self.assertEqual(
                returned["reference_sources"],
                [src["frame_id"] for src in strongest["sources"]],
            )
            self.assertEqual(returned["status"], "reobserved")
            self.assertTrue(returned["matched"])


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class FieldSurvey(unittest.IsolatedAsyncioTestCase):
    async def test_native_slide_survey_with_recovery_and_independent_revisit(self):
        await self.run_article(("weak", "strong", "clean"), [1, 2, 0], 2)

    @unittest.skipUnless(
        os.getenv("TRIACT_SHUFFLED_FULL") == "1",
        "Optional shuffled full-rack timing run; raw replay runs on every test",
    )
    async def test_last_field_wins_after_moving_marks_to_another_location(self):
        await self.run_article(("clean", "weak", "strong"), [0, 1, 2], 3)

    async def run_article(self, article, counts, winner):
        import cv2

        old_threads = cv2.getNumThreads()
        cv2.setNumThreads(1)
        self.addCleanup(cv2.setNumThreads, old_threads)
        # The console runs in a child process and separately decodes both stage
        # JPEGs. Avoid nested CV/BLAS pools competing with the real-time PTYs.
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "OPENCV_FOR_THREADS_NUM": "1",
                    "OPENBLAS_NUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                },
            )
        )
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            load = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, _, rid, origin = await installed_field(
                stack,
                root,
                optical_plant=partial(MetricInspectionSlide, order=article),
                camera_timeout_s=5,
                instrument_options=mount_field_focus,
                stage_navigation_setup=navigation_setup,
                load_slide=False,
                drive_loads={3: load, 4: load},
                clutch_axes=(3, 4),
                goal="Inspect three user-requested fields on an optical witness slide and revisit the strongest repeatable dark mark.",
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            channels = await stack.enter_async_context(
                stdio_client(params, errlog=stack.enter_context(open(os.devnull, "w")))
            )
            client = await stack.enter_async_context(ClientSession(*channels))
            await client.initialize()
            contacts = field.contact_fixture
            await contacts.key()
            field.rack.set_clutch(3, "released", hand_pulses=8)
            await asyncio.sleep(0.04)
            field.rack.set_clutch(3, "engaged")
            await asyncio.sleep(0.04)
            points = [[-1.2, 0.0], [0.0, 0.9], [1.2, 0.0]]

            async def transfer_contacts():
                await contacts.sensors_for_transfer(True, slot=1, start_timeout=45)
                await contacts.sensors_for_transfer(False, slot=1, start_timeout=240)

            handoff = asyncio.create_task(transfer_contacts())
            try:
                result = await survey(client, rid, points, tolerance_mm=0.35, slot=1)
                await handoff
            finally:
                handoff.cancel()
                await asyncio.gather(handoff, return_exceptions=True)
            self.assertEqual(result["cassette"]["returned_revision"], 2)
            self.assertEqual(result["status"], "reobserved", result["summary"])
            self.assertEqual(result["selected_field"], winner)
            self.assertEqual(
                [len(r["field"]["marks"]) for r in result["fields"]], counts
            )
            if winner == len(points):
                self.assertTrue(
                    result["departure"]["command_key"].endswith("-departure")
                )
            self.assertGreater(result["departure"]["minimum_separation_mm"], 0)
            self.assertTrue(result["revisit"]["field"]["matched"])
            self.assertFalse(result["unresolved_fields"])
            self.assertEqual(focus_count(field), 0)
            self.assertEqual(field.rack.connection.info().active, 0)
            records = [*result["fields"], result["revisit"]]
            self.assertEqual([f["focus_pulses"] for f in records], [40] * 4)
            sources = [s for r in records for s in r["field"]["sources"]]
            self.assertEqual(len({s["frame_id"] for s in sources}), 8)
            self.assertTrue(all(s["pixel_sha256"] in field.exposures for s in sources))

            def motion():
                return [
                    plant_snapshot(field.rack.plants[i])["emitted_steps"]
                    for i in (1, 3, 4)
                ]

            pulses = motion()
            self.assertEqual(
                await survey(client, rid, points, tolerance_mm=0.35, slot=1), result
            )
            self.assertEqual(motion(), pulses)
            await call(
                client,
                "finish_session",
                run_id=rid,
                key="finish-survey",
                summary=result["summary"],
            )
            directory = root / "runs" / rid
            replay = await asyncio.to_thread(replay_run, directory)
            self.assertEqual(
                [r["status"] for r in replay],
                ["observed", "observed", "observed", "reobserved"],
            )
            if (target := os.getenv("TRIACT_FIELD_SURVEY_REVIEW")) and winner == 2:
                out = Path(target)
                out.mkdir(parents=True, exist_ok=True)
                (out / "survey.json").write_text(
                    json.dumps(result, indent=2, allow_nan=False) + "\n"
                )
                save_archives(directory, out)
                (out / "replay.json").write_text(json.dumps(replay, indent=2) + "\n")
                if chrome := os.getenv("TRIACT_CHROMIUM"):
                    from playwright.async_api import async_playwright

                    async with async_playwright() as playwright:
                        browser = await playwright.chromium.launch(
                            executable_path=chrome, args=["--no-sandbox"]
                        )
                        try:
                            page = await browser.new_page(
                                viewport={"width": 1440, "height": 1080}
                            )
                            await page.goto(f"{origin}/#run/{rid}")
                            last_row = page.locator("#field-visits tr").last
                            await (
                                page.locator("#field-conclusion")
                                .filter(has_text=result["summary"])
                                .wait_for()
                            )
                            self.assertEqual(
                                await page.locator("#field-visits tr").count(), 4
                            )
                            await last_row.get_by_role("button").first.click()
                            preview = await page.locator("#frame-image").get_attribute(
                                "src"
                            )
                            self.assertTrue(
                                preview.endswith(
                                    "/"
                                    + result["revisit"]["field"]["sources"][0]["frame"]
                                )
                            )
                            await page.locator("#frame-image").evaluate(
                                "(img) => img.decode()"
                            )
                            await page.locator("#field-survey").screenshot(
                                path=str(out / "fields.png")
                            )
                            await page.locator("#view").screenshot(
                                path=str(out / "return-field.png")
                            )
                        finally:
                            await browser.close()


if __name__ == "__main__":
    unittest.main()
