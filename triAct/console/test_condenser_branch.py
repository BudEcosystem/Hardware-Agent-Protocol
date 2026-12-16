"""Exercise separate condenser and glass rails through an agent's ordinary tool connection."""

import asyncio
import csv
import hashlib
import json
import os
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from triAct.firmware.test_gateway_play import LOAD
from triAct.loader.client import HubLoader, Op

from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from .test_stage_position import navigation_setup


@unittest.skipUnless(ClientSession, "MCP client required")
class SeparateCondenser(unittest.IsolatedAsyncioTestCase):
    async def test_tune_transmitted_field_then_stow_the_same_glass(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            stack.enter_context(
                patch.dict(
                    os.environ,
                    {"OPENBLAS_NUM_THREADS": "1", "OPENCV_FOR_THREADS_NUM": "1"},
                )
            )
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            cfg = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, client, rid, origin = await installed_field(
                stack,
                root,
                drive_loads={3: cfg, 4: cfg},
                clutch_axes=(3, 4),
                stage_navigation_setup=navigation_setup,
                goal="Tune the condenser and iris using the ruled glass, then return it to shelf one.",
            )
            log = stack.enter_context(open(os.devnull, "w"))
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            streams = await stack.enter_async_context(stdio_client(params, errlog=log))
            session = await stack.enter_async_context(ClientSession(*streams))
            await session.initialize()
            reply = await session.call_tool(
                "tune_field_optics",
                dict(
                    run_id=rid,
                    key="survey-light",
                    reason="Find the illumination setting with the strongest repeatable contrast on this field.",
                ),
            )
            self.assertFalse(reply.isError, str(reply.content[:1])[:1500])
            receipt = reply.structuredContent["result"]["field_optics"]
            self.assertEqual(receipt["status"], "confirmed")
            self.assertEqual(field.position(), (20, 24))
            self.assertEqual(len(receipt["samples"]), 10)
            for sample in receipt["samples"]:
                raw = (
                    root / "camera/frames" / sample["frame_id"] / "sensor.raw"
                ).read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                self.assertEqual(digest, sample["sha256"])
                independent = field.records[digest]
                self.assertEqual(independent["supplied_port"], 0)
                self.assertEqual(
                    independent["condenser_pulses"], sample["condenser_pulses"]
                )

            transfer = asyncio.create_task(
                field.contact_fixture.sensors_for_transfer(
                    False, slot=1, start_timeout=15
                )
            )
            try:
                landing = await client.command(
                    rid,
                    "stow",
                    "transfer",
                    "Return the same ruled slide to its registered shelf.",
                    direction="return",
                    slide_id="ruled-reference",
                    slot_number=1,
                    expected_tick=1,
                )
                await transfer
            finally:
                transfer.cancel()
                await asyncio.gather(transfer, return_exceptions=True)
            physical = HubLoader(field.rack.connection, None).command(Op.READ)
            self.assertTrue(
                physical.split_supply
                and physical.motor_supplies_off
                and not physical.aux_permit
            )
            self.assertEqual(field.rack.dock.read()[:2], (1, 1))
            fd = field.rack.supply_trace.fileno()
            trace_bytes = os.pread(fd, os.fstat(fd).st_size, 0)
            trace = [
                list(map(int, row))
                for row in csv.reader(trace_bytes.decode().splitlines())
            ]
            self.assertTrue(
                any(glass and held and action for _, glass, _, _, held, action in trace)
            )
            self.assertTrue(
                any(condenser and permit for _, _, condenser, permit, _, _ in trace)
            )
            for _, glass, condenser, permit, held, action in trace:
                self.assertFalse(glass and condenser)
                if permit:
                    self.assertTrue(condenser and not glass and not held and not action)
                if glass or action:
                    self.assertTrue(held and not condenser and not permit)
            # Epochs cover both independent modes, including stow AFTER the final condenser move.
            last_aux = max(i for i, row in enumerate(trace) if row[3])
            self.assertTrue(any(row[1] and row[5] for row in trace[last_aux + 1 :]))
            if output := os.getenv("TRIACT_CONDENSER_REVIEW"):
                destination = Path(output)
                destination.mkdir(parents=True, exist_ok=True)
                with ZipFile(
                    destination / "field-run.zip", "w", ZIP_DEFLATED
                ) as archive:
                    for sample in receipt["samples"]:
                        frame = sample["frame_id"]
                        archive.write(
                            root / "camera/frames" / frame / "sensor.raw",
                            f"frames/{frame}.raw",
                        )
                    archive.writestr("field.json", json.dumps(receipt, indent=2))
                    observations = {
                        s["sha256"]: field.records[s["sha256"]]
                        for s in receipt["samples"]
                    }
                    archive.writestr(
                        "exposure-motion.json", json.dumps(observations, indent=2)
                    )
                    archive.writestr("return.json", json.dumps(landing, indent=2))
                    archive.writestr(
                        "supplies.csv",
                        b"ms,glass,condenser,aux_permit,held,loader_action\n"
                        + trace_bytes,
                    )
                    archive.write(root / "runs" / rid / "events.jsonl", "events.jsonl")
