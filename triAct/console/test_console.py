"""Exercise acquisition, stopping, replay and process interruption over local HTTP."""

import json
import hashlib
import io
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np


class ConsoleIntegration(unittest.TestCase):
    def setUp(self):
        self.storage = tempfile.TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.launch()

    def launch(self):
        cmd = [
            sys.executable,
            "-m",
            "triAct.console",
            "--port",
            "0",
            "--data",
            self.storage.name,
            "--pace",
            "0.01",
            "--empty",
        ]
        self.process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=Path(__file__).resolve().parents[2],
        )
        self.addCleanup(self.close_process, self.process)
        line = self.process.stdout.readline()
        match = re.search(r"http://127\.0\.0\.1:\d+", line)
        if not match:
            self.fail(f"Console failed to start: {line}")
        self.base = match[0]

    @staticmethod
    def close_process(proc):
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)
        proc.stdout.close()

    def api(self, path, data=None):
        request = Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    def observe(self, run_id, until):
        events = []
        while True:
            packet = self.api(f"/api/runs/{run_id}/events?after={len(events)}&wait=5")
            events.extend(packet["events"])
            self.assertEqual(packet["count"], len(events))
            if until(packet["run"], events):
                return packet["run"], events
            self.assertEqual(packet["run"]["status"], "running", packet["run"])

    def test_acquisition_and_saved_evidence(self):
        run = self.api("/api/runs", {"seed": 7})["run"]["id"]
        with self.assertRaises(HTTPError) as busy:
            self.api("/api/runs", {"seed": 5})
        self.assertEqual(busy.exception.code, 409)
        final, events = self.observe(run, lambda meta, _: meta["status"] != "running")
        self.assertEqual(final["status"], "complete", final)
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        measurement = self.api(f"/api/runs/{run}/measurement")
        self.assertAlmostEqual(
            measurement["value"], 49.0, delta=measurement["uncertainty"]
        )
        self.assertTrue(any(e["kind"] == "decision" for e in events))
        last_frame = events[-1]["frame"]
        with urlopen(f"{self.base}/api/runs/{run}/image/{last_frame}") as image:
            self.assertEqual(image.read(8), b"\x89PNG\r\n\x1a\n")
        frame = next(e for e in events if e["kind"] == "frame")
        with urlopen(f"{self.base}/api/runs/{run}/{frame['raw_frame']}") as sensor:
            pixels = np.load(io.BytesIO(sensor.read()), allow_pickle=False)
        self.assertEqual(
            hashlib.sha256(pixels.tobytes()).hexdigest(), frame["pixel_sha256"]
        )
        with urlopen(f"{self.base}/api/runs/{run}/trace") as trace:
            self.assertEqual([json.loads(line) for line in trace], events)
        self.close_process(self.process)
        self.launch()
        self.assertEqual(self.api("/api/runs")["runs"][0], final)
        replay = self.api(f"/api/runs/{run}/events?after={len(events) - 1}")
        self.assertEqual(replay["events"], events[-1:])

    def test_agent_controls_can_reconnect_and_retry_one_move(self):
        run = self.api(
            "/api/runs", {"source": "agent", "goal": "Inspect the reference ruling."}
        )["run"]["id"]
        endpoint = f"/api/runs/{run}/command"
        start = self.api(
            endpoint,
            {
                "key": "read-1",
                "action": "read",
                "reason": "Establish the starting pose.",
            },
        )["result"]
        cmd = {
            "key": "probe-x",
            "action": "jog",
            "axis": "stage_x_knob",
            "revolutions": 0.025,
            "reason": "Measure the image shift caused by this knob.",
        }
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: self.api(endpoint, cmd), range(2)))
        self.assertEqual(replies[0], replies[1])
        self.assertGreater(
            replies[0]["result"]["state"]["x_um"], start["state"]["x_um"]
        )
        with self.assertRaises(HTTPError) as conflict:
            self.api(endpoint, dict(cmd, revolutions=-0.025))
        self.assertEqual(conflict.exception.code, 409)
        with self.assertRaises(HTTPError) as limit:
            self.api(
                endpoint,
                dict(cmd, key="bad-focus", axis="focus_coarse", revolutions=-0.7),
            )
        self.assertEqual(limit.exception.code, 400)
        obs = self.api(
            endpoint,
            {
                "key": "capture",
                "action": "capture",
                "reason": "Inspect the shifted field.",
            },
        )["result"]
        self.assertIn("raw_frame", obs)
        done = {
            "key": "finish",
            "action": "finish",
            "reason": "Recorded one observed field shift.",
        }
        self.assertEqual(self.api(endpoint, done)["result"]["last_frame"], obs["frame"])
        final, events = self.observe(run, lambda meta, _: meta["status"] != "running")
        self.assertEqual(final["status"], "complete")
        self.assertEqual(sum(e.get("command_key") == "probe-x" for e in events), 1)
        self.assertEqual(
            self.api(endpoint, done)["result"],
            self.api(f"/api/runs/{run}/agent-result"),
        )
        with self.assertRaises(HTTPError):
            self.api(endpoint, dict(cmd, key="after-finish"))

    def test_stop_and_interruption(self):
        run = self.api("/api/runs", {})["run"]["id"]
        self.observe(run, lambda _, ev: any(e["kind"] == "move" for e in ev))
        self.api(f"/api/runs/{run}/stop", {})
        final, events = self.observe(run, lambda meta, _: meta["status"] != "running")
        self.assertEqual(final["status"], "cancelled", final)
        self.assertFalse(any(e["kind"] == "measurement" for e in events))
        run = self.api("/api/runs", {})["run"]["id"]
        self.observe(run, lambda _, ev: len(ev) > 2)
        self.close_process(self.process)
        self.launch()
        packet = self.api(f"/api/runs/{run}/events")
        self.assertEqual(packet["run"]["status"], "interrupted")
        self.assertTrue(packet["events"])
        with self.assertRaises(HTTPError) as no_result:
            self.api(f"/api/runs/{run}/measurement")
        self.assertEqual(no_result.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
