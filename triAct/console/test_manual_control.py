import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np

from .agent_control import validate
from .focus_home import compact
from .gauge_experiment import call
from .manual_control import checked_spindle, observe_handwheel
from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)
from .test_stage_recovery import MarkedSlide, PROFILE


async def calibrate_marked_stage(tool):
    keys = []
    for label, x, y in (
        ("origin", 0, 0),
        ("x", 40, 0),
        ("xr", -40, 0),
        ("y", 0, 40),
        ("yr", 0, -40),
        ("both", 20, 20),
    ):
        for axis, step in (("AX03", x), ("AX04", y)):
            if step:
                await tool("drive_pod", label + axis, axis=axis, pulses=step)
        await tool("capture_stage_reference", label)
        keys.append(label)
    return (await tool("calibrate_stage", "map", frame_keys=keys))["stage_registration"]


class ClutchWitness(unittest.IsolatedAsyncioTestCase):
    async def test_simulated_sample_cannot_be_attributed_to_installed_encoder(self):
        origin = dict(
            axis="AX03",
            uid="unit",
            boot=1,
            clutch_required=True,
            clutch_state="engaged",
            clutch_epoch=0,
            gateway_epoch="run",
            encoder_evidence="measured",
        )
        raw = SimpleNamespace(
            value={**origin, "encoder_edges": 5, "motor_permit": False, "vm_mv": 0},
            evidence="simulated",
            epoch="run",
            sequence=5,
        )
        device = SimpleNamespace(
            ports={"AX03": ("unit", object())},
            axis_state=AsyncMock(return_value=origin),
        )
        with patch(
            "triAct.console.installed.current_observation",
            new=AsyncMock(return_value=raw),
        ):
            with self.assertRaisesRegex(
                ValueError, "identity, observation order or signal"
            ):
                await observe_handwheel(
                    SimpleNamespace(device=device, cancel=lambda: False), "AX03", 100
                )

    def test_legacy_missing_and_fitted_witnesses(self):
        legacy = dict(
            axis="AX03",
            uid="ident",
            boot=1,
            absolute_pulses=20,
            encoder_edges=5,
            reference_valid=True,
        )
        self.assertIs(checked_spindle(legacy, required=False), legacy)
        missing = checked_spindle(legacy, required=True)
        self.assertFalse(missing["reference_valid"])
        self.assertEqual(missing["clutch_state"], "unsupported")
        good = {
            **legacy,
            "clutch_state": "engaged",
            "clutch_epoch": 3,
            "clutch_required": True,
        }
        self.assertTrue(checked_spindle(good, required=True)["reference_valid"])
        for state in ("released", "invalid", "transition", "unsupported"):
            self.assertFalse(
                checked_spindle(dict(good, clutch_state=state), required=True)[
                    "reference_valid"
                ]
            )
        self.assertNotEqual(compact(good), compact(dict(good, clutch_epoch=4)))
        self.assertNotIn("clutch_epoch", compact(legacy))
        with self.assertRaises(ValueError):
            validate(
                dict(
                    action="observe_handwheel",
                    axis="AX03",
                    duration_ms=False,
                    reason="Read clutch",
                )
            )


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class InstalledHandwheel(unittest.IsolatedAsyncioTestCase):
    async def test_manual_release_and_camera_only_location(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, api, rid, origin = await installed_field(
                st,
                root,
                optical_plant=MarkedSlide,
                clutch_axes=(3, 4),
                instrument_options={"stage_landmark": PROFILE},
                goal="Find the field on the marked glass after manual stage use.",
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

            async def tool(name, key, **args):
                return await call(
                    client,
                    name,
                    run_id=rid,
                    key=key,
                    reason="Track manual stage use and locate the marked field optically.",
                    **args,
                )

            model = await calibrate_marked_stage(tool)
            trace_path = root / "runs" / rid / "events.jsonl"

            async def wait_for_sample(state, predicate=lambda _: True):
                async with asyncio.timeout(8):
                    while True:
                        if watching.done():
                            await watching
                            self.fail(
                                f"Observation ended before the expected {state} sample."
                            )
                        lines = trace_path.read_bytes().splitlines()
                        samples = [
                            json.loads(line).get("handwheel_sample", {})
                            for line in lines
                            if line.endswith(b"}")
                        ]
                        if any(
                            s.get("clutch_state") == state and predicate(s)
                            for s in samples
                        ):
                            return
                        await asyncio.sleep(0.015)

            watching = asyncio.create_task(
                tool("observe_handwheel", "watch", axis="AX03", duration_ms=2500)
            )
            try:
                await wait_for_sample("engaged")
                field.rack.set_clutch(3, "released", hand_pulses=16)
                await wait_for_sample("released")
                field.rack.set_clutch(3, "released", hand_pulses=0)
                await wait_for_sample(
                    "released",
                    lambda s: s["encoder_edges"]
                    == model["samples"][-1]["encoder_edges"][0],
                )
                field.manual_xy_px = np.array([5.6, 1.7])
                field.rack.set_clutch(3, "engaged")
                hand = (await watching)["handwheel"]
            finally:
                watching.cancel()
                await asyncio.gather(watching, return_exceptions=True)
            self.assertTrue(hand["initial"]["reference_valid"])
            self.assertFalse(hand["final"]["reference_valid"])
            self.assertTrue(hand["epoch_changed"])
            self.assertEqual(
                hand["initial"]["encoder_edges"], hand["final"]["encoder_edges"]
            )
            self.assertTrue(
                all(
                    not s["motor_permit"] and s["vm_mv"] < 1000 for s in hand["samples"]
                )
            )
            self.assertEqual(
                (
                    await tool(
                        "observe_handwheel", "watch", axis="AX03", duration_ms=2500
                    )
                )["handwheel"],
                hand,
            )
            for name, key, args in (
                (
                    "drive_pod",
                    "stale",
                    dict(axis="AX03", pulses=10, from_frame_key="both"),
                ),
                ("drive_pod", "direct", dict(axis="AX03", pulses=10)),
                ("observe_handwheel", "no-pickup", dict(axis="AX06", duration_ms=200)),
            ):
                with self.assertRaises(RuntimeError):
                    await tool(name, key, **args)
            start = field.positions()
            located = (
                await tool(
                    "photograph_stage_landmark",
                    "found",
                    registration_run=rid,
                    registration_key="map",
                )
            )["passive_location"]
            np.testing.assert_allclose(
                located["field_offset_xy_px"],
                field.manual_xy_px,
                atol=0.5,
            )
            self.assertNotIn("absolute_pulses", located["stage"]["AX03"])
            self.assertEqual(
                located["stage"]["AX03"]["clutch_epoch"], hand["final"]["clutch_epoch"]
            )
            self.assertEqual(field.positions(), start)
            for s in located["samples"]:
                self.assertEqual(field.exposures[s["sha256"]]["pulses"], start)
            await tool(
                "remember_observation",
                "note",
                topic="stage.handwheel",
                note="Located the marked glass by camera after the clutch event.",
                evidence_keys=["watch", "found"],
            )
            # Change optical identity without changing the two spindle readbacks.
            field.scene = field.make_scene(18)
            with self.assertRaisesRegex(RuntimeError, "mark"):
                await tool(
                    "photograph_stage_landmark",
                    "wrong-glass",
                    registration_run=rid,
                    registration_key="map",
                )
            await call(
                client,
                "finish_session",
                run_id=rid,
                key="finish",
                summary="Recorded the released and re-engaged clutch and optically located the field.",
            )
            if out := os.getenv("TRIACT_HANDWHEEL_REVIEW"):
                dest = Path(out)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "handover.json").write_text(
                    json.dumps(
                        dict(
                            run_id=rid,
                            handwheel=hand,
                            location=located,
                            plant=dict(
                                final_pulses=start,
                                manual_field_shift_xy_px=field.manual_xy_px.tolist(),
                            ),
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                shutil.make_archive(
                    str(dest / "session"), "zip", root_dir=root / "runs", base_dir=rid
                )

    async def test_agent_recovers_photos_after_incomplete_powered_move(self):
        from .handback_experiment import resume_observation
        from .test_stage_recovery import MATRIX

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, _, rid, origin = await installed_field(
                st,
                root,
                optical_plant=MarkedSlide,
                clutch_axes=(3,),
                instrument_options={"stage_landmark": PROFILE},
                goal="Use the marked glass to recheck the field if a planned motion is interrupted.",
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

            async def tool(name, key, **args):
                return await call(
                    client,
                    name,
                    run_id=rid,
                    key=key,
                    reason="Measure the marked field before moving the stage.",
                    **args,
                )

            await calibrate_marked_stage(tool)
            start = field.positions()
            move = asyncio.create_task(
                tool(
                    "drive_pod",
                    "interrupted",
                    axis="AX03",
                    pulses=70,
                    from_frame_key="both",
                )
            )
            try:
                async with asyncio.timeout(5):
                    while field.positions()[0] < start[0] + 5:
                        if move.done():
                            self.fail(str(await move))
                        await asyncio.sleep(0.002)
                field.rack.set_clutch(3, "released")
                with self.assertRaises(RuntimeError):
                    await move
            finally:
                move.cancel()
                await asyncio.gather(move, return_exceptions=True)
            stopped = field.positions()
            self.assertTrue(start[0] < stopped[0] < start[0] + 70, stopped)
            hist = await call(client, "recover_command", run_id=rid, key="interrupted")
            self.assertEqual(hist["command"]["state"], "outcome_unknown")
            field.manual_xy_px = np.array([2.5, -1.25])
            recovery = asyncio.create_task(
                resume_observation(client, rid, "interrupted", rid, "map")
            )
            try:
                async with asyncio.timeout(12):
                    while True:
                        if recovery.done():
                            self.fail(str(await recovery))
                        new_events = [
                            p
                            for p in (root / "runs").glob("*/events.jsonl")
                            if p.parent.name != rid
                            and b'"handwheel_sample"' in p.read_bytes()
                        ]
                        if new_events:
                            break
                        await asyncio.sleep(0.025)
                field.rack.set_clutch(3, "engaged")
                result = await recovery
            finally:
                recovery.cancel()
                await asyncio.gather(recovery, return_exceptions=True)
            self.assertNotEqual(result["run_id"], rid)
            self.assertEqual(result["status"], "located")
            np.testing.assert_allclose(
                result["location"]["field_offset_xy_px"],
                MATRIX @ (np.array(stopped) - start) + field.manual_xy_px,
                atol=0.55,
            )
            self.assertFalse(result["clutch"]["reference_valid"])
            self.assertEqual(field.positions(), stopped)
            other = result["run_id"]
            run = root / "runs" / other
            trace = [
                json.loads(line)
                for line in (run / "events.jsonl").read_bytes().splitlines()
            ]
            self.assertFalse(any(e["kind"] == "move" for e in trace))
            self.assertEqual(len([e for e in trace if e["kind"] == "frame"]), 2)
            original_shift = field.manual_xy_px.copy()
            field.rack.set_clutch(3, "released")
            await asyncio.sleep(0.04)
            field.manual_xy_px = original_shift + [3.0, 2.0]
            field.rack.set_clutch(3, "engaged")
            fresh = await resume_observation(
                client, rid, "interrupted", rid, "map", run_id=other
            )
            self.assertEqual(fresh["status"], "located")
            self.assertGreater(
                fresh["observed_by_unix_ns"], result["observed_by_unix_ns"]
            )
            self.assertTrue(
                set(fresh["evidence_keys"]).isdisjoint(result["evidence_keys"])
            )
            self.assertTrue(
                {s["frame_id"] for s in fresh["location"]["samples"]}.isdisjoint(
                    s["frame_id"] for s in result["location"]["samples"]
                )
            )
            np.testing.assert_allclose(
                fresh["location"]["field_offset_xy_px"],
                MATRIX @ (np.array(stopped) - start) + field.manual_xy_px,
                atol=0.55,
            )
            final_trace = [
                json.loads(line)
                for line in (run / "events.jsonl").read_bytes().splitlines()
            ]
            self.assertFalse(any(e["kind"] == "move" for e in final_trace))
            self.assertEqual(len([e for e in final_trace if e["kind"] == "frame"]), 4)
            self.assertEqual(field.positions(), stopped)
            await call(
                client,
                "finish_session",
                run_id=other,
                key="finish",
                summary=result["summary"],
            )
            if out := os.getenv("TRIACT_INTERRUPTED_HAND_REVIEW"):
                dest = Path(out)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "interruption.json").write_text(
                    json.dumps(
                        dict(
                            recovery=result,
                            repeated_observation=fresh,
                            interrupted=hist["command"],
                            plant=dict(
                                start=start,
                                stopped=stopped,
                                manual_shift_px=original_shift.tolist(),
                                repeated_manual_shift_px=field.manual_xy_px.tolist(),
                            ),
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                from zipfile import ZipFile, ZIP_DEFLATED

                with ZipFile(
                    dest / "interrupted-sessions.zip", "w", ZIP_DEFLATED
                ) as archive:
                    for folder in (root / "runs" / rid, run):
                        for p in sorted(folder.rglob("*")):
                            if p.is_file():
                                archive.write(p, p.relative_to(folder.parent))
