"""Exercise a third-party MCP client across real stdio, HTTP and BHMS transports."""

import asyncio
import base64
from contextlib import asynccontextmanager
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from .agent_stdio import LocalConsole

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class AdapterTransport(unittest.TestCase):
    def test_no_retry_after_an_ambiguous_relative_move(self):
        c = LocalConsole("http://127.0.0.1:8765")
        with patch("triAct.console.agent_stdio.http.client.HTTPConnection") as factory:
            conn = factory.return_value
            conn.getresponse.side_effect = ConnectionResetError(
                "peer closed after dispatch"
            )
            with self.assertRaisesRegex(RuntimeError, "same key 'one-jog'"):
                asyncio.run(
                    c.command(
                        "20261121T000000Z-deadbeef",
                        "one-jog",
                        "jog",
                        "Correct the midpoint",
                        axis="stage_x_knob",
                        revolutions=0.025,
                    )
                )
            self.assertEqual(conn.request.call_count, 1)


@unittest.skipIf(ClientSession is None, "optional mcp==1.26.0 dependency")
class AgentStdioIntegration(unittest.TestCase):
    def test_reconnect_images_replayed_key_and_browser_visible_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "triAct.console",
                    "--port",
                    "0",
                    "--data",
                    temp,
                    "--pace",
                    "0",
                    "--empty",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=Path(__file__).resolve().parents[2],
            )
            try:
                line = proc.stdout.readline()
                self.assertRegex(line, r"http://127\.0\.0\.1:\d+", line)
                url = re.search(r"http://127\.0\.0\.1:\d+", line)[0]
                asyncio.run(self.exercise(url, root))
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                proc.stdout.close()

    async def exercise(self, url, root):
        @asynccontextmanager
        async def connect():
            cfg = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", url],
            )
            with open(os.devnull, "w") as errors:
                async with (
                    stdio_client(cfg, errlog=errors) as (read, write),
                    ClientSession(read, write) as mcp,
                ):
                    await mcp.initialize()
                    yield mcp

        async def call(mcp, name, args):
            out = await mcp.call_tool(name, args)
            self.assertFalse(out.isError, str(out.content[:1]))
            return out

        async with connect() as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            self.assertEqual(
                tools,
                {
                    "open_session",
                    "list_sessions",
                    "session_history",
                    "recover_command",
                    "read_inventory",
                    "read_loader_dock",
                    "transfer_slide",
                    "read_pose",
                    "observe_handwheel",
                    "measure_stage_datum",
                    "position_stage",
                    "read_stage_workspace",
                    "photograph_stage_landmark",
                    "read_control_image",
                    "inspect_specimen_region",
                    "inspect_metric_field",
                    "annotate_specimen",
                    "read_focus_reference",
                    "read_objective_identity",
                    "find_and_load_slide",
                    "read_slide_identity",
                    "home_focus",
                    "autofocus",
                    "park_field_focus",
                    "adjust_illumination",
                    "tune_field_optics",
                    "verify_beam_path",
                    "measure_gauge",
                    "capture_stage_reference",
                    "calibrate_stage",
                    "plan_stage_shift",
                    "locate_stage_landmark",
                    "recover_stage_shift",
                    "verify_stage_shift",
                    "drive_pod",
                    "remember_observation",
                    "recall_observations",
                    "jog",
                    "set_objective",
                    "set_optic",
                    "capture",
                    "capture_at_exposure",
                    "finish_session",
                    "stop_session",
                },
            )
            opened = (
                await call(
                    client,
                    "open_session",
                    dict(
                        goal="Inspect the etched reference.", seed=7, backend="firmware"
                    ),
                )
            ).structuredContent
            ident = opened["run_id"]
            self.assertEqual(opened["viewer"], f"{url}/#run/{ident}")
            start = (
                await call(
                    client,
                    "read_pose",
                    dict(
                        run_id=ident, key="origin", reason="Read the initial encoders."
                    ),
                )
            ).structuredContent["result"]
            args = dict(
                run_id=ident,
                key="shift-x",
                reason="Check how the field shifts.",
                axis="stage_x_knob",
                revolutions=0.025,
            )
            original = (await call(client, "jog", args)).structuredContent["result"]
            self.assertGreater(original["state"]["x_um"] - start["state"]["x_um"], 10)
            self.assertEqual(original["operation"]["device"], "triact-ax03")
            self.assertFalse(original["operation"]["result"]["motor_permit"])
        # Killing the first stdio server leaves the same bench available to a new process.
        async with connect() as client:
            recent = (await call(client, "list_sessions", {})).structuredContent["runs"]
            self.assertEqual(recent[0]["id"], ident)
            self.assertEqual(recent[0]["status"], "running")
            repeated = (await call(client, "jog", args)).structuredContent["result"]
            self.assertEqual(repeated, original)
            refused = await client.call_tool("jog", dict(args, revolutions=0.1))
            self.assertTrue(refused.isError)
            self.assertIn("different command", refused.content[0].text)
            obj = (
                await call(
                    client,
                    "set_objective",
                    dict(
                        run_id=ident,
                        key="index",
                        reason="Inspect the fine markings.",
                        magnification=20,
                    ),
                )
            ).structuredContent
            self.assertEqual(obj["result"]["state"]["objective"], 20)
            snap = dict(run_id=ident, key="photo", reason="Observe the indexed field.")
            ocular = await call(
                client,
                "set_optic",
                dict(
                    run_id=ident,
                    key="close-port",
                    reason="Check photo-port extinction.",
                    control="beam_path",
                    value="ocular",
                ),
            )
            self.assertEqual(
                ocular.structuredContent["result"]["operation"]["pod_axis"], "AX08"
            )
            self.assertEqual(
                ocular.structuredContent["result"]["operation"]["action"],
                "read_spindle",
            )
            dark = await call(
                client,
                "capture",
                dict(snap, key="dark", reason="Record the blocked camera port."),
            )
            lamp = await call(
                client,
                "set_optic",
                dict(
                    run_id=ident,
                    key="set-lamp",
                    reason="Set dimmer for the target.",
                    control="brightness_pct",
                    value=42,
                ),
            )
            self.assertEqual(
                lamp.structuredContent["result"]["state"]["brightness_pct"], 42
            )
            await call(
                client,
                "set_optic",
                dict(
                    run_id=ident,
                    key="open-port",
                    reason="Inspect the feature.",
                    control="beam_path",
                    value="camera",
                ),
            )
            native = await call(client, "capture", snap)
            self.assertNotEqual(
                dark.structuredContent["result"]["pixel_sha256"],
                native.structuredContent["result"]["pixel_sha256"],
            )
            result = native.structuredContent["result"]
            image = next(b for b in native.content if b.type == "image")
            self.assertEqual(image.mimeType, "image/png")
            payload = base64.b64decode(image.data, validate=True)
            with Image.open(io.BytesIO(payload)) as png:
                self.assertEqual(png.size, (256, 256))
            self.assertEqual((root / ident / result["frame"]).read_bytes(), payload)
            again = await call(client, "capture", snap)
            self.assertEqual(again.structuredContent, native.structuredContent)
            self.assertEqual(
                next(b.data for b in again.content if b.type == "image"), image.data
            )
            done = (
                await call(
                    client,
                    "finish_session",
                    dict(
                        run_id=ident,
                        key="finish",
                        summary="Captured the 20× reference view.",
                    ),
                )
            ).structuredContent["result"]
            self.assertEqual(
                done, json.loads((root / ident / "agent-result.json").read_text())
            )
            trace = [
                json.loads(row)
                for row in (root / ident / "events.jsonl").read_text().splitlines()
            ]
            self.assertEqual(
                sum(
                    e.get("command_key") == "shift-x" and e["kind"] == "move"
                    for e in trace
                ),
                1,
            )
            self.assertEqual(
                sum(
                    e.get("command_key") == "photo" and e["kind"] == "frame"
                    for e in trace
                ),
                1,
            )
            for _ in range(30):
                latest = (await call(client, "list_sessions", {})).structuredContent[
                    "runs"
                ][0]
                if latest["status"] == "complete":
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(latest["status"], "complete")
            other = (
                await call(client, "open_session", dict(goal="Check stop."))
            ).structuredContent["run_id"]
            await call(client, "stop_session", dict(run_id=other))
            for _ in range(60):
                item = next(
                    row
                    for row in (
                        await call(client, "list_sessions", {})
                    ).structuredContent["runs"]
                    if row["id"] == other
                )
                if item["status"] == "cancelled":
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(item["status"], "cancelled")

            await self.compare_cassette_slides(client, root)

    async def compare_cassette_slides(self, client, root):
        import numpy as np

        session = await client.call_tool(
            "open_session",
            dict(
                goal="Compare the etched standard with a blank slide.",
                stand="gemko",
                cassette=True,
            ),
        )
        self.assertFalse(session.isError, session.content[0].text)
        run = session.structuredContent["run_id"]

        async def cmd(tool, key, why, **kwargs):
            report = await client.call_tool(
                tool, dict(run_id=run, key=key, reason=why, **kwargs)
            )
            self.assertFalse(report.isError, report.content[0].text)
            return report.structuredContent["result"]

        await cmd(
            "set_optic",
            "beam",
            "Illuminate the camera path.",
            control="beam_path",
            value="camera",
        )
        await cmd(
            "set_optic",
            "lamp",
            "Set the same brightness for both samples.",
            control="brightness_pct",
            value=57,
        )
        initial = await cmd(
            "read_inventory", "initial", "Identify the reference and control slides."
        )
        tick = initial["loader"]["tick"]
        samples = {}
        for index in (2, 4):
            slide = initial["registered_slots"][index - 1]
            args = dict(
                direction="load", slide_id=slide, slot_number=index, expected_tick=tick
            )
            why = "Image this registered slide."
            loaded = await cmd("transfer_slide", f"load-{index}", why, **args)
            replay = await cmd("transfer_slide", f"load-{index}", why, **args)
            self.assertEqual(loaded, replay)
            self.assertEqual(loaded["loader"]["stage"], slide)
            frame = await cmd(
                "capture",
                f"image-{index}",
                "Compare the transmitted intensity and markings.",
            )
            samples[slide] = np.load(
                root / run / frame["raw_frame"], allow_pickle=False
            )
            wrong = await client.call_tool(
                "transfer_slide",
                dict(
                    run_id=run,
                    key=f"stale-{index}",
                    reason="Return after the previous read.",
                    **dict(args, direction="return"),
                ),
            )
            self.assertTrue(wrong.isError)
            returned = await cmd(
                "transfer_slide",
                f"return-{index}",
                "Return it to its registered home.",
                **dict(
                    args, direction="return", expected_tick=loaded["loader"]["tick"]
                ),
            )
            self.assertEqual(returned["loader"]["slots"], initial["registered_slots"])
            tick = returned["loader"]["tick"]
        self.assertGreater(samples["gauge"].std(), 2 * samples["blank-02"].std())
        evidence = ["image-2", "image-4"]
        remembered = await cmd(
            "remember_observation",
            "save",
            "Retain the control comparison.",
            topic="etched glass",
            note="The etched reference produced greater image variation than the blank at the same lamp setting.",
            evidence_keys=evidence,
        )
        self.assertEqual(
            [r["command_key"] for r in remembered["observation"]["evidence"]], evidence
        )
        invalid = await client.call_tool(
            "remember_observation",
            dict(
                run_id=run,
                key="bad-evidence",
                reason="Test the evidence link.",
                topic="etched glass",
                note="Unobserved.",
                evidence_keys=["missing-capture"],
            ),
        )
        self.assertTrue(invalid.isError)
        done = await client.call_tool(
            "finish_session",
            dict(
                run_id=run,
                key="done",
                summary="The etched slide had greater image variation. Both slides are home.",
            ),
        )
        self.assertFalse(done.isError, done.content[0].text)
        self.assertEqual(done.structuredContent["result"]["loader"]["stage"], "")
        trace = [
            json.loads(row)
            for row in (root / run / "events.jsonl").read_text().splitlines()
        ]
        phases = [e for e in trace if "loader_phase" in e]
        self.assertTrue(
            any(
                e["slide_id"] == "blank-02" and e["loader"]["gripper"] == "blank-02"
                for e in phases
            )
        )
        self.assertTrue(all(e["loader_phase"]["command_sequence"] for e in phases))
        self.assertEqual(
            sum(e.get("axis") == "loader" and e["kind"] == "move" for e in trace), 4
        )
        for _ in range(100):
            rows = (await client.call_tool("list_sessions", {})).structuredContent[
                "runs"
            ]
            if rows[0]["status"] == "complete":
                break
            await asyncio.sleep(0.05)
        second = await client.call_tool(
            "open_session",
            dict(goal="Review the previous comparison.", stand="gemko", cassette=True),
        )
        run = second.structuredContent["run_id"]
        recalled = await cmd(
            "recall_observations",
            "prior",
            "Inspect the source images.",
            topic="etched glass",
        )
        self.assertEqual(recalled["observations"], [remembered["observation"]])
        await client.call_tool(
            "finish_session",
            dict(
                run_id=run,
                key="close",
                summary="Recovered the previous observation and both image references.",
            ),
        )
