"""Lost-response and abrupt console-process recovery through stock stdio, HTTP and native controllers."""

import asyncio
import base64
from contextlib import AsyncExitStack, asynccontextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from .session_history import CommandJournal
from .test_field_optics import installed_field
from .test_agent_stdio import ClientSession

if ClientSession:
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client


class HistoryStates(unittest.TestCase):
    def test_no_legacy_replay_or_false_disposition(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = CommandJournal(Path(tmp))
            self.assertFalse(j.inspect(active=False)["journal_available"])
            self.assertFalse(j.path.exists())
            j.prepare()
            for key in ("one", "two", "three"):
                j.accept(key, {"action": "drive", "axis": "AX03", "pulses": 10})
            j.dispatched("one")
            j.settle("one", "completed", result={"operation": {"id": "op-selected"}})
            j.dispatched("two")
            for live, states in (
                (True, ["completed", "dispatched", "queued"]),
                (False, ["completed", "outcome_unknown", "never_dispatched"]),
            ):
                first = j.inspect(active=live, limit=2)
                last = j.inspect(active=live, after=first["next_after"])
                self.assertTrue(first["more"])
                self.assertFalse(last["more"])
                self.assertEqual(
                    [i["state"] for i in first["commands"] + last["commands"]], states
                )
            self.assertNotIn("receipt", j.inspect(active=False, key="two")["command"])
            self.assertIsNone(j.inspect(active=False, key="absent")["command"])
            with self.assertRaises(ValueError):
                j.inspect(active=True, limit=100000)


@asynccontextmanager
async def stdio(url):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "triAct.console.agent_stdio", "--url", url]
    )
    with open(os.devnull, "w") as errors:
        async with stdio_client(params, errlog=errors) as streams, ClientSession(
            *streams
        ) as session:
            await session.initialize()
            yield session


async def tool(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    if result.isError:
        raise AssertionError(str(result.content)[:1700])
    return result.structuredContent


async def run_console(directory, profile):
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "triAct.console",
        "--empty",
        "--data",
        str(directory),
        "--instrument",
        str(profile),
        "--port",
        "0",
        "--pace",
        "0",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    line = (await asyncio.wait_for(proc.stdout.readline(), 10)).decode()
    if "http://127.0.0.1:" not in line:
        proc.kill()
        await proc.wait()
        raise AssertionError(line)
    return proc, line.split()[-1]


async def stop_process(proc):
    if proc.returncode is None:
        proc.terminate()
    await proc.wait()


@unittest.skipUnless(ClientSession, "external MCP dependency")
class InstalledRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_recover_lost_reply_and_crash_during_real_move(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            hosts = []
            launch = asyncio.create_subprocess_exec

            async def track(*args, **kwargs):
                proc = await launch(*args, **kwargs)
                if "triAct.console" in args:
                    hosts.append(proc)
                return proc

            with patch("asyncio.create_subprocess_exec", side_effect=track):
                field, _, client, run, url = await installed_field(
                    st,
                    root,
                    goal="Recover a physical-controller slide position and camera record after disconnection.",
                )
            self.assertEqual(len(hosts), 1)
            # The disconnected client transmits its intention then closes its TCP socket before receiving a receipt.
            command = {
                "key": "client-lost",
                "action": "drive",
                "axis": "AX03",
                "pulses": 16,
                "reason": "Translate the preloaded reference.",
            }
            _, socket = await asyncio.open_connection(client.host, client.port)
            body = json.dumps(command).encode()
            socket.write(
                (
                    f"POST /api/runs/{run}/command HTTP/1.1\r\nHost: {client.host}:{client.port}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                ).encode()
                + body
            )
            await socket.drain()
            socket.close()
            await socket.wait_closed()
            async with stdio(url) as mcp:
                listed = (await tool(mcp, "list_sessions"))["runs"]
                self.assertEqual(listed[0]["id"], run)
                async with asyncio.timeout(10):
                    while True:
                        page = (await tool(mcp, "session_history", run_id=run))[
                            "result"
                        ]
                        rows = page["commands"]
                        motion = next(
                            (r for r in rows if r["arguments"]["action"] == "drive"),
                            None,
                        )
                        if motion and motion["state"] == "completed":
                            break
                        await asyncio.sleep(0.02)
                receipt = (
                    await tool(mcp, "recover_command", run_id=run, key=motion["key"])
                )["result"]["command"]["receipt"]
                self.assertEqual(receipt["operation"]["result"]["absolute_pulses"], 16)
                self.assertEqual(field.pulses(3), 16)
                replay = await client.request(client.path(run) + "/command", command)
                self.assertEqual(replay["result"], receipt)
                self.assertEqual(field.pulses(3), 16)
                saved = (
                    await tool(
                        mcp,
                        "capture",
                        run_id=run,
                        key="landed-image",
                        reason="Photograph the recovered field.",
                    )
                )["result"]
                p = root / "runs" / run / saved["frame"]
                self.assertTrue(p.is_file())

            # Arm a second real motor operation and observe emitted pulses before terminating just the console.
            # The USB hub, loader, nine pods and camera service survive independently.
            async def submit(key, action, **args):
                return await client.command(
                    run, key, action, "Exercise the abrupt loss boundary.", **args
                )

            underway = asyncio.create_task(
                submit("in-flight", "drive", axis="AX03", pulses=79)
            )
            async with asyncio.timeout(8):
                while field.pulses(3) <= 17:
                    if underway.done():
                        self.fail(str(underway.result()))
                    await asyncio.sleep(0.002)
            queued = asyncio.create_task(submit("waiting-camera", "capture"))
            async with asyncio.timeout(5):
                while True:
                    peek = await client.request(
                        client.path(run) + "/command-history?key=waiting-camera"
                    )
                    if peek["command"] and peek["command"]["state"] == "queued":
                        break
                    await asyncio.sleep(0.001)
            at_crash = field.pulses(3)
            self.assertLess(at_crash, 95)
            hosts[0].kill()
            await hosts[0].wait()
            transport = await asyncio.gather(underway, queued, return_exceptions=True)
            self.assertTrue(all(isinstance(item, RuntimeError) for item in transport))
            new, url2 = await run_console(root / "runs", root / "instrument.json")
            st.push_async_callback(stop_process, new)
            async with stdio(url2) as mcp:
                history = (await tool(mcp, "session_history", run_id=run))["result"]
                self.assertFalse(history["session_open"])
                self.assertEqual(history["run"]["status"], "interrupted")
                states = {r["key"]: r["state"] for r in history["commands"]}
                self.assertEqual(states["in-flight"], "outcome_unknown")
                self.assertEqual(states["waiting-camera"], "never_dispatched")
                unknown = (
                    await tool(mcp, "recover_command", run_id=run, key="in-flight")
                )["result"]["command"]
                self.assertNotIn("receipt", unknown)
                previous = (
                    await tool(mcp, "recover_command", run_id=run, key="landed-image")
                )["result"]["command"]
                self.assertEqual(previous["receipt"], saved)
                recovered_pixels = await mcp.call_tool(
                    "recover_command",
                    dict(run_id=run, key="landed-image", include_preview=True),
                )
                self.assertFalse(recovered_pixels.isError)
                self.assertEqual(
                    base64.b64decode(recovered_pixels.content[-1].data), p.read_bytes()
                )
                again = (
                    await tool(mcp, "recover_command", run_id=run, key="client-lost")
                )["result"]["command"]
                self.assertEqual(again["receipt"], receipt)
                closed = await mcp.call_tool(
                    "drive_pod",
                    dict(
                        run_id=run,
                        key="in-flight",
                        axis="AX03",
                        pulses=79,
                        reason="Exercise the abrupt loss boundary.",
                    ),
                )
                self.assertTrue(closed.isError)
                # The independent gateway may finish the already-issued move. Prove the new stationary observations add zero pulses.
                async with asyncio.timeout(12):
                    while field.pulses(3) != 95:
                        await asyncio.sleep(0.02)
                await asyncio.sleep(0.6)
                newrun = (
                    await tool(
                        mcp,
                        "open_session",
                        backend="installed",
                        cassette=True,
                        goal="Re-identify the landed physical controllers before acquiring a new field.",
                    )
                )["run_id"]
                observed = (
                    await tool(
                        mcp,
                        "read_pose",
                        run_id=newrun,
                        key="current",
                        reason="Read the commissioned stage spindle after process loss.",
                    )
                )["result"]
                spindle = observed["state"]["spindles"]["AX03"]
                self.assertEqual(spindle["absolute_pulses"], 95)
                self.assertLess(spindle["vm_mv"], 1000)
                custody = (
                    await tool(
                        mcp,
                        "read_inventory",
                        run_id=newrun,
                        key="custody",
                        reason="Check the independent cassette contacts and custody journal.",
                    )
                )["result"]["loader"]
                self.assertEqual(custody["stage"], "ruled-reference")
                self.assertFalse(custody["uncertain"])
                current = (
                    await tool(
                        mcp,
                        "capture",
                        run_id=newrun,
                        key="fresh",
                        reason="Acquire a new objective-bound field after re-identification.",
                    )
                )["result"]
                self.assertNotEqual(current["raw_frame"], "")
                self.assertEqual(field.pulses(3), 95)
                await tool(
                    mcp,
                    "finish_session",
                    run_id=newrun,
                    key="finished",
                    summary="Re-identified the stage and custody, and acquired a fresh field.",
                )
                if destination := os.environ.get("TRIACT_SESSION_RECOVERY_REVIEW"):
                    dest = Path(destination)
                    dest.mkdir(parents=True, exist_ok=True)
                    proof = dict(
                        evidence="installed-services/native-PTY-and-camera-SDK-fixture",
                        first_run=run,
                        second_run=newrun,
                        history=history,
                        first_operation=receipt["operation"],
                        pulses_when_console_killed=at_crash,
                        reidentified_spindle=spindle,
                        custody=custody,
                        accepted_images=[],
                    )
                    for run_id, frame in ((run, saved), (newrun, current)):
                        fp = root / "runs" / run_id / frame["frame"]
                        raw = root / "runs" / run_id / frame["raw_frame"]
                        sub = dest / run_id
                        sub.mkdir(exist_ok=True)
                        for f in (fp, raw):
                            (sub / f.name).write_bytes(f.read_bytes())
                        proof["accepted_images"].append(
                            dict(
                                run_id=run_id,
                                frame=fp.name,
                                original=raw.name,
                                original_file_sha256=hashlib.sha256(
                                    raw.read_bytes()
                                ).hexdigest(),
                                pixel_sha256=frame["pixel_sha256"],
                            )
                        )
                    (dest / "recovery.json").write_text(
                        json.dumps(proof, indent=2) + "\n"
                    )
