"""Run a complete MCP slide inspection against six independently moving glass bodies."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from triAct.firmware.test_gateway_play import LOAD
from triAct.loader.retained_plant import RetainedPlant
from .test_field_optics import (
    ClientSession,
    RuledField,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from .test_stage_position import navigation_setup


class ShelfTarget(RuledField):
    def __call__(self, seq):
        state = self.physical_cassette.snapshot()
        seated = [g["uid"] for g in state["glass"] if "stage-clip" in g["holders"]]
        self.flat = seated != ["ruled-reference"]
        raw = super().__call__(seq)
        self.records[hashlib.sha256(raw).hexdigest()]["on_stage"] = seated
        return raw


@unittest.skipUnless(ClientSession, "Requires MCP")
class RetainedInspection(unittest.IsolatedAsyncioTestCase):
    async def test_load_identify_light_and_return_without_moving_other_five(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            plant = RetainedPlant(initial_slot=4)
            plant.glass[0].uid = "ruled-reference"
            cfg = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, _, run, url = await installed_field(
                stack,
                root,
                load_slide=False,
                retained_plant=plant,
                optical_plant=ShelfTarget,
                drive_loads={3: cfg, 4: cfg},
                clutch_axes=(3, 4),
                stage_navigation_setup=navigation_setup,
                goal="Find repeatable contrast on the ruled reference and put it back in its shelf.",
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", url],
            )
            stream = await stack.enter_async_context(
                stdio_client(params, errlog=stack.enter_context(open(os.devnull, "w")))
            )
            mcp = await stack.enter_async_context(ClientSession(*stream))
            await mcp.initialize()

            async def call(name, key, reason, **args):
                reply = await mcp.call_tool(
                    name, dict(run_id=run, key=key, reason=reason, **args)
                )
                self.assertFalse(reply.isError, str(reply.content)[:700])
                return reply.structuredContent["result"]

            def inspect_plant():
                snapshot = field.physical_cassette.snapshot()
                self.assertFalse(snapshot["incidents"])
                self.assertEqual(
                    [g["shelf"] for g in snapshot["glass"][1:]], list(range(2, 7))
                )
                return snapshot

            def empty_stage_control(seq):
                field(seq)
                self.assertTrue(field.flat)

            empty_stage_control(8700)
            before = inspect_plant()
            args = dict(slide_id="ruled-reference", slot_number=1)
            load = await call(
                "transfer_slide",
                "load",
                "Retrieve the ruled reference from shelf one.",
                direction="load",
                expected_tick=0,
                **args,
            )
            self.assertEqual(load["loader"]["stage"], "ruled-reference")
            self.assertEqual(load["loader"]["pickup_revision"], 1)
            on_stage = inspect_plant()
            self.assertEqual(on_stage["glass"][0]["holders"], ["stage-clip"])
            optics = await call(
                "tune_field_optics",
                "light",
                "Measure the iris and condenser with the ruled glass.",
            )
            receipt = optics["field_optics"]
            self.assertEqual(receipt["status"], "confirmed")
            observed = {}
            for sample in receipt["samples"]:
                fid = sample["frame_id"]
                original = (root / "camera/frames" / fid / "sensor.raw").read_bytes()
                digest = hashlib.sha256(original).hexdigest()
                self.assertEqual(digest, sample["sha256"])
                native = field.records[digest]
                self.assertEqual(
                    (native["on_stage"], native["flat"], native["supplied_port"]),
                    (["ruled-reference"], False, 0),
                )
                observed[fid] = native
            self.assertEqual(len(observed), 10)
            stow = await call(
                "transfer_slide",
                "stow",
                "Return the inspected glass to its original shelf.",
                direction="return",
                expected_tick=1,
                **args,
            )
            empty_stage_control(8701)
            after = inspect_plant()
            self.assertEqual(stow["loader"]["revision"], 2)
            self.assertEqual(stow["loader"]["slots"], [g.uid for g in plant.glass])
            self.assertEqual([g["shelf"] for g in after["glass"]], list(range(1, 7)))
            self.assertEqual(field.rack.connection.info().active, 0)
            count = len(plant.history)
            repeated = await call(
                "transfer_slide",
                "stow",
                "Return the inspected glass to its original shelf.",
                direction="return",
                expected_tick=1,
                **args,
            )
            self.assertEqual(repeated["loader"]["revision"], 2)
            self.assertEqual(len(plant.history), count)
            events_path = root / "runs" / run / "events.jsonl"
            sampled = [
                e["loader_phase"]
                for e in map(json.loads, events_path.read_text().splitlines())
                if "loader_phase" in e
            ]
            self.assertTrue(any(row.get("gate") == "open" for row in sampled))
            self.assertTrue(
                any(
                    row.get("clip") == "open" and row["jaw"] == "at grip"
                    for row in sampled
                )
            )
            self.assertTrue(
                any(
                    row.get("clip") == "closed" and row["jaw"] == "open"
                    for row in sampled
                )
            )
            self.assertTrue(
                any(
                    row.get("jaw") == "at grip" and row["glass"] == "between pads"
                    for row in sampled
                )
            )
            if target := os.getenv("TRIACT_RETAINED_SESSION"):
                out = Path(target)
                out.parent.mkdir(parents=True, exist_ok=True)
                with ZipFile(out, "w", ZIP_DEFLATED) as archive:
                    for label, obj in (
                        ("before", before),
                        ("on-stage", on_stage),
                        ("after", after),
                        ("load", load["loader"]),
                        ("return", stow["loader"]),
                        ("field", receipt),
                        ("exposures", observed),
                        ("outputs", plant.history),
                    ):
                        archive.writestr(
                            label + ".json", json.dumps(obj, indent=2) + "\n"
                        )
                    for fid in observed:
                        archive.write(
                            root / "camera/frames" / fid / "sensor.raw",
                            "frames/" + fid + ".raw",
                        )
                    archive.write(events_path, "events.jsonl")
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
                            await page.goto(f"{url}/#run/{run}")
                            await (
                                page.locator("#timeline small")
                                .filter(has_text="Gate closed")
                                .first.wait_for()
                            )
                            await (
                                page.locator("#timeline small")
                                .filter(has_text="stage clip")
                                .first.wait_for()
                            )
                            await page.locator(".card.activity").screenshot(
                                path=str(out.with_name("activity.png"))
                            )
                        finally:
                            await browser.close()

    async def test_loss_of_ext_during_withdrawal_preserves_glass_and_fences_custody(
        self,
    ):
        from bhms.client import Client
        from triAct.firmware.hub.transport import Command
        from triAct.loader.endpoint import DEVICE

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            plant = RetainedPlant()
            plant.glass[0].uid = "ruled-reference"
            cfg = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, _, _, _ = await installed_field(
                stack,
                root,
                load_slide=False,
                retained_plant=plant,
                drive_loads={3: cfg, 4: cfg},
                clutch_axes=(3, 4),
                stage_navigation_setup=navigation_setup,
            )
            address = json.loads((root / "ports/ports.json").read_text())[DEVICE]
            endpoint = await stack.enter_async_context(
                await Client.connect(address, strict=True)
            )
            pin = json.loads((root / "instrument.json").read_text())[
                "loader_dock_sha256"
            ]
            lease = (await endpoint.leases_acquire([DEVICE], 20000)).lease.lease_id
            stack.push_async_callback(endpoint.leases_release, lease)
            args = dict(
                direction="load",
                expected_revision=0,
                slide_id="ruled-reference",
                slot=1,
                dock_sha256=pin,
            )

            async def invoke(key):
                op = (
                    await endpoint.actions_invoke(
                        DEVICE,
                        "transfer_slide",
                        args,
                        lease_id=lease,
                        operation_key=key,
                        wait_ms=10,
                    )
                ).operation
                while not op.settled:
                    op = (
                        await endpoint.operations_wait(op.operation_id, 250)
                    ).operation
                return op

            attempt = asyncio.create_task(invoke("lose-rail"))
            try:
                async with asyncio.timeout(12):
                    while True:
                        seen = field.physical_cassette.snapshot()
                        if (
                            seen["action"] == "X_CLEAR"
                            and seen["x_mm"] < -108
                            and seen["glass"][0]["spans_gate"]
                        ):
                            break
                        await asyncio.sleep(0.002)
                hub = field.rack.connection
                state = hub.info()
                self.assertEqual(state.active, 9)
                hub.command(Command.DROP, 9, expected_generation=state.generation)
                stopped = await attempt
            finally:
                attempt.cancel()
                await asyncio.gather(attempt, return_exceptions=True)
            self.assertNotEqual(stopped.state, "completed")
            inventory = (
                await endpoint.properties_read(DEVICE, "inventory", fresh=True)
            ).observation.value
            self.assertTrue(inventory["uncertain"])
            self.assertFalse(inventory["claim_ready"])
            frozen = field.physical_cassette.snapshot()
            self.assertFalse(frozen["power"] or frozen["incidents"])
            self.assertIn("jaw-travel-bolt", frozen["glass"][0]["holders"])
            self.assertTrue(frozen["glass"][0]["spans_gate"])
            self.assertEqual(frozen["gate_mm"], 3.75)
            refused = await invoke("repeat-after-cut")
            self.assertNotEqual(refused.state, "completed")
            self.assertEqual(
                field.physical_cassette.snapshot()["glass"], frozen["glass"]
            )
            self.assertEqual(hub.info().active, 0)
            if target := os.getenv("TRIACT_RETAINED_SESSION"):
                Path(target).with_name("interrupted.json").write_text(
                    json.dumps(
                        dict(
                            source="Native hub power removed through the relay protocol during X withdrawal",
                            request=stopped.state,
                            repeated=refused.state,
                            inventory=inventory,
                            before_cut=seen,
                            settled=frozen,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
