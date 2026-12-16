import asyncio
from contextlib import AsyncExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import cv2
import numpy as np

from .spot_inspection import inspect
from .test_field_optics import (
    ClientSession,
    StdioServerParameters,
    installed_field,
    stdio_client,
)


class TexturedGlass:
    """Generate independent sensor words from emitted native stage steps and a fixed optical mask."""

    size = 384

    def __init__(self, rack):
        self.rack = rack
        self.visible = True
        self.slipping = False
        self.slipping_axes = set()
        self.blank = False
        self.exposures = {}
        rng = np.random.default_rng(65120)
        surface = cv2.GaussianBlur(
            rng.normal(size=(520, 520)).astype(np.float32), (0, 0), 3
        )
        self.texture = (2580 + 160 * surface / surface.std()).clip(2100, 3060)
        self.x, self.y = np.meshgrid(
            np.arange(self.size, dtype=np.float32),
            np.arange(self.size, dtype=np.float32),
        )
        self.glass = [(78, 171), (213, 100)]
        self.fixed = [(310, 274)]

    def pos(self):
        return [
            int.from_bytes(
                os.pread(self.rack.plants[i].fileno(), 8, 0), "little", signed=True
            )
            for i in (3, 4)
        ]

    def __call__(self, seq):
        commanded = self.pos()
        x, y = [
            0 if axis in self.slipping_axes else pos
            for axis, pos in zip(("AX03", "AX04"), commanded)
        ]
        dx, dy = (
            (0, 0) if self.slipping else (-0.62 * x + 0.22 * y, 0.17 * x + 0.53 * y)
        )
        field = cv2.remap(
            self.texture, self.x + 60 - dx, self.y + 60 - dy, cv2.INTER_LINEAR
        )
        if self.blank:
            field.fill(2580)
        if self.visible:
            for (cx, cy), (ox, oy) in [(p, (dx, dy)) for p in self.glass] + [
                (p, (0, 0)) for p in self.fixed
            ]:
                rr = (self.x - cx - ox) ** 2 + (self.y - cy - oy) ** 2
                field -= 1450 / (1 + np.exp(np.clip((rr - 35) / 6, -40, 40)))
        field[::2, ::2] *= 1.04
        field[1::2, 1::2] *= 0.95
        field += np.random.default_rng(seq).normal(0, 3, field.shape)
        raw = np.rint(field).clip(0, 4095).astype("<u2").tobytes()
        self.exposures[hashlib.sha256(raw).hexdigest()] = dict(
            sequence=seq,
            emitted_pulses=commanded,
            image_displacement_xy=[dx, dy],
            supplied_port=int.from_bytes(
                os.pread(self.rack.rails.fileno(), 1, 0), "little"
            ),
        )
        return raw


@unittest.skipUnless(ClientSession, "optional MCP dependency")
class SpotInspection(unittest.IsolatedAsyncioTestCase):
    async def test_stationary_glass_on_x_uses_the_independent_y_drive(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, api, rid, origin = await installed_field(
                st, root, optical_plant=TexturedGlass
            )
            field.slipping_axes.add("AX03")
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            pipes = await st.enter_async_context(
                stdio_client(params, errlog=st.enter_context(open(os.devnull, "w")))
            )
            client = await st.enter_async_context(ClientSession(*pipes))
            await client.initialize()
            result = await inspect(client, rid, max_probe_pulses=20)
            first = result["previous_probe"]
            self.assertEqual(
                (first["status"], first["probe"]["axis"]), ("inconclusive", "AX03")
            )
            self.assertEqual(
                (result["status"], result["probe"]["axis"]), ("classified", "AX04")
            )
            for trial, emitted, shift in (
                (first, [20, 0], [0, 0]),
                (result, [0, 20], [4.4, 10.6]),
            ):
                moved = field.exposures[trial["frames"][2]["source_sha256"]]
                self.assertEqual(moved["emitted_pulses"], emitted)
                np.testing.assert_allclose(moved["image_displacement_xy"], shift)
            np.testing.assert_allclose(
                result["texture"][1]["shift_xy_px"], [4.4, 10.6], atol=0.6
            )
            self.assertEqual(
                len(
                    {
                        r["frame_id"]
                        for trial in (first, result)
                        for r in trial["frames"]
                    }
                ),
                10,
            )
            self.assertEqual(
                sorted(p["classification"] for p in result["marks"]),
                ["image_fixed", "moves_with_glass", "moves_with_glass"],
            )
            count = len(field.exposures)
            self.assertEqual(result, await inspect(client, rid, max_probe_pulses=20))
            self.assertEqual(len(field.exposures), count)
            self.assertEqual(field.pos(), [0, 0])
            await api.command(rid, "done", "finish", result["summary"])
            if out := os.getenv("TRIACT_SPOT_AXIS_REVIEW"):
                dest = Path(out)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "recovered-axis.json").write_text(
                    json.dumps(result, indent=2) + "\n"
                )
                shutil.make_archive(
                    str(dest / "alternate-session"),
                    "zip",
                    root_dir=root / "runs",
                    base_dir=rid,
                )

    async def test_clipped_slide_chooses_temporary_integration_and_confirms_restoration(
        self,
    ):
        from .test_camera_exposure import MeteredCamera

        class BrightGlass(TexturedGlass):
            def __call__(self, seq):
                # Optical signal before the camera mock integrates and clips it.
                latent = np.frombuffer(super().__call__(seq), dtype="<u2").astype(float)
                return np.rint(latent * 1.78).astype("<u2").tobytes()

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, api, rid, origin = await installed_field(
                st, root, optical_plant=BrightGlass, camera_factory=MeteredCamera
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            streams = await st.enter_async_context(
                stdio_client(params, errlog=st.enter_context(open(os.devnull, "w")))
            )
            client = await st.enter_async_context(ClientSession(*streams))
            await client.initialize()
            result = await inspect(client, rid, max_probe_pulses=20)
            self.assertEqual(result["status"], "classified", result["summary"])
            self.assertEqual(len(result["rejected_exposures"]), 1)
            initial = result["rejected_exposures"][0]["source"]
            self.assertEqual(initial["exposure_us"], 10000)
            self.assertGreater(initial["saturated_count"], 0.015 * field.size**2)
            self.assertEqual(result["selected_exposure_us"], 5000)
            self.assertTrue(all(r["exposure_us"] == 5000 for r in result["frames"]))
            self.assertEqual(field.pos(), [0, 0])
            base = await api.command(
                rid,
                "restored",
                "capture",
                "Independently confirm the camera default after the five trials.",
            )
            self.assertEqual(base["sensor"]["exposure_us"], 10000)
            self.assertEqual(
                [p["label"] for p in result["annotation"]["points"]].count(
                    "Moves with glass"
                ),
                2,
            )
            if out := os.getenv("TRIACT_SPOT_EXPOSURE_REVIEW"):
                dest = Path(out)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "exposure.json").write_text(json.dumps(result, indent=2) + "\n")
                (dest / "restored.json").write_text(
                    json.dumps(base["sensor"], indent=2) + "\n"
                )
            await api.command(rid, "done", "finish", result["summary"])
            if out:
                shutil.make_archive(
                    str(dest / "exposure-session"),
                    "zip",
                    root_dir=root / "runs",
                    base_dir=rid,
                )

    async def test_separate_specimen_and_optical_marks_then_replay_and_refuse_a_stale_move(
        self,
    ):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, api, rid, origin = await installed_field(
                st,
                root,
                optical_plant=TexturedGlass,
                goal="Determine which marks move with the glass and which stay fixed in the image.",
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            channels = await st.enter_async_context(
                stdio_client(params, errlog=st.enter_context(open(os.devnull, "w")))
            )
            client = await st.enter_async_context(ClientSession(*channels))
            await client.initialize()
            result = await inspect(client, rid, max_probe_pulses=20)
            self.assertEqual(result["status"], "classified", result["summary"])
            annotation = result["annotation"]
            self.assertEqual(annotation["frame_id"], result["frames"][0]["frame_id"])
            self.assertEqual(
                annotation["source_sha256"], result["frames"][0]["source_sha256"]
            )
            self.assertEqual(len(annotation["points"]), 3)
            self.assertEqual(len(result["frames"]), 5)
            self.assertEqual(field.pos(), [0, 0])
            self.assertEqual(
                sorted(m["classification"] for m in result["marks"]),
                ["image_fixed", "moves_with_glass", "moves_with_glass"],
            )
            for mark in result["marks"]:
                truth = (
                    field.fixed
                    if mark["classification"] == "image_fixed"
                    else field.glass
                )
                self.assertLess(
                    min(np.linalg.norm(np.array(mark["xy"]) - p) for p in truth), 1.2
                )
            evidence = [field.exposures[f["source_sha256"]] for f in result["frames"]]
            self.assertTrue(all(e["supplied_port"] == 0 for e in evidence))
            np.testing.assert_allclose(
                result["texture"][1]["shift_xy_px"],
                evidence[2]["image_displacement_xy"],
                atol=0.6,
            )
            count = len(field.exposures)
            self.assertEqual(result, await inspect(client, rid, max_probe_pulses=20))
            self.assertEqual(len(field.exposures), count)
            for key, override in (
                ("wrong-hash", dict(source_sha256="a" * 64)),
                ("outside", dict(points=[{"x": 384, "y": 0, "label": "Outside"}])),
                ("mismatched-key", dict(frame_key=result["capture_keys"][2])),
            ):
                args = (
                    dict(
                        frame_id=annotation["frame_id"],
                        source_sha256=annotation["source_sha256"],
                        frame_key=result["capture_keys"][0],
                        points=annotation["points"],
                    )
                    | override
                )
                with self.assertRaises(ValueError):
                    await api.command(
                        rid,
                        key,
                        "annotate_specimen",
                        "Check the exact frame before annotating.",
                        **args,
                    )
            self.assertEqual(len(field.exposures), count)
            with self.assertRaisesRegex(ValueError, "differ from"):
                await api.command(
                    rid,
                    "stale",
                    "drive",
                    "Check that a displaced-field command cannot move the returned stage.",
                    axis="AX03",
                    pulses=8,
                    from_frame_key=result["capture_keys"][3],
                )
            self.assertEqual(field.pos(), [0, 0])
            if out := os.getenv("TRIACT_SPOT_REVIEW"):
                dst = Path(out)
                dst.mkdir(parents=True, exist_ok=True)
                (dst / "inspection.json").write_text(
                    json.dumps(result, indent=2) + "\n"
                )
                (dst / "optical-plant.json").write_text(
                    json.dumps(evidence, indent=2) + "\n"
                )
            field.slipping = True
            refused = await inspect(client, rid, max_probe_pulses=19)
            self.assertEqual(refused["status"], "inconclusive", refused)
            self.assertEqual(refused["marks"], [])
            self.assertEqual(field.pos(), [0, 0])
            field.visible = False
            empty = await inspect(client, rid, max_probe_pulses=18)
            self.assertEqual(empty["status"], "no_repeatable_marks")
            self.assertIsNone(empty["probe"])
            field.visible = field.blank = True
            bland = await inspect(client, rid, max_probe_pulses=17)
            self.assertEqual(bland["status"], "inconclusive")
            self.assertIsNone(bland["probe"])
            await api.command(rid, "done", "finish", result["summary"])
            if out:
                folder = root / "runs" / rid
                shutil.make_archive(
                    str(dst / "session"), "zip", root_dir=folder.parent, base_dir=rid
                )
                (dst / "faults.json").write_text(
                    json.dumps([refused, empty, bland], indent=2) + "\n"
                )
