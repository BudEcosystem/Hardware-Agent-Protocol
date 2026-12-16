"""Installed protocol fixture. The off-encoder slide offset exists only in camera scene synthesis."""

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
from xml.etree import ElementTree

import cv2
import numpy as np

from . import test_stage_registration as baseline
from .stage_landmark_art import design, svg
from .stage_registration import (
    calibrate_stage,
    plan_shift,
    recover_stage_shift,
    validate_stage_landmark,
)
from .test_field_optics import (
    installed_field,
    ClientSession,
    StdioServerParameters,
    stdio_client,
)

PROFILE = dict(
    qualification_id="marked-field-fixture-17",
    slide_id="ruled-reference",
    objective=10,
    marker_id=17,
    unique_on_slide=True,
)
MATRIX = np.array([[-0.64, 0.18], [0.14, 0.56]])


class MarkedSlide:
    """A registered etched code, rulings and textured glass, seen through RGGB photosites."""

    size = 256

    def __init__(self, rack):
        self.rack = rack
        self.manual_xy_px = np.zeros(2)
        self.scene = self.make_scene(17)
        self.exposures = {}

    @staticmethod
    def make_scene(code):
        target = design((256.0, 256.0), (256, 256), code, True, 2.0)
        # Render the actual dimensioned artwork large, then integrate over photosites.
        scale = 4
        image = np.full((512 * scale, 512 * scale), 3200, np.float32)
        for x, y, w, h in target["rects"]:
            x0, y0, x1, y1 = np.rint(
                (np.array([x, y, x + w, y + h]) + 256) * scale
            ).astype(int)
            image[y0:y1, x0:x1] = 600
        for x, y, r in target["dots"]:
            xy = tuple(np.rint((np.array([x, y]) + 256) * scale).astype(int))
            cv2.circle(image, xy, round(r * scale), 600.0, thickness=-1)
        return cv2.GaussianBlur(
            cv2.resize(image, (512, 512), interpolation=cv2.INTER_AREA), (0, 0), 1.05
        )

    def positions(self):
        return [
            int.from_bytes(
                os.pread(self.rack.plants[i].fileno(), 8, 0), "little", signed=True
            )
            for i in (3, 4)
        ]

    def __call__(self, seq):
        p = self.positions()
        v = MATRIX @ p + self.manual_xy_px
        yy, xx = np.indices((self.size, self.size), dtype="float32")
        image = cv2.remap(
            self.scene,
            xx + np.float32(128 - v[0]),
            yy + np.float32(128 - v[1]),
            cv2.INTER_LINEAR,
        )
        image *= 1 - 0.06 * ((xx - 128) ** 2 + (yy - 128) ** 2) / 32768
        image[::2, ::2] *= 1.03
        image[1::2, 1::2] *= 0.96
        image += np.random.default_rng(seq).normal(0, 2.5, image.shape)
        payload = np.rint(image).clip(0, 4095).astype("<u2").tobytes()
        self.exposures[hashlib.sha256(payload).hexdigest()] = dict(
            pulses=p, manual_xy_px=self.manual_xy_px.tolist()
        )
        return payload


class RecoveryRules(unittest.TestCase):
    def setUp(self):
        self.f = baseline.StageImages()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_dimensioned_artwork_preserves_tag_clocking_and_actual_process_limits(self):
        artwork = design((256.0, 256.0), (256, 256), 17, True, 2.0)
        document = ElementTree.fromstring(svg(artwork, 10, "test calibrated"))
        self.assertEqual(
            (document.get("width"), document.get("height")), ("75mm", "25mm")
        )
        group = document.find("{*}g")
        self.assertEqual(group.get("transform"), "translate(37500 12500)")
        image = np.full((128, 128), 255, dtype=np.uint8)
        for rect in group.findall("{*}rect"):
            x, y, w, h = (float(rect.get(k)) for k in ("x", "y", "width", "height"))
            image[
                round(64 + y) : round(64 + y + h), round(64 + x) : round(64 + x + w)
            ] = 0
        detected = cv2.aruco.ArucoDetector(
            cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        ).detectMarkers(image)
        self.assertEqual(detected[1].ravel().tolist(), [17])
        self.assertEqual(artwork["cell_um"], 12.0)
        self.assertGreater(len(group.findall("{*}circle")), 100)
        with self.assertRaisesRegex(ValueError, "cannot resolve"):
            design((256.0, 256.0), (256, 256), 17, True, 10.0)
        with self.assertRaisesRegex(ValueError, "cannot resolve"):
            design((256.0, 256.0), (64, 64), 17, True, 1.0)

    def test_no_landmark_legacy_archive_and_constant_count_offset(self):
        f = self.f
        model = f.fit()
        current = [f.frame(6, (5, 5), slip=(4, 0)), f.frame(7, (15, 15), slip=(4, 0))]
        with self.assertRaisesRegex(ValueError, "field moved"):
            plan_shift(f.root, model, current, [0, 0])
        del model["specimen_anchor"]
        with self.assertRaisesRegex(ValueError, "field moved"):
            plan_shift(f.root, model, current, [0, 0])
        with self.assertRaisesRegex(ValueError, "specimen anchor"):
            recover_stage_shift(
                f.root,
                f.root,
                model,
                [f.frame(i + 6, (10, 10)) for i in range(5)],
                [0, 0],
            )
        for k, value in (
            ("objective", True),
            ("marker_id", 50),
            ("unique_on_slide", False),
        ):
            with self.assertRaises(ValueError):
                validate_stage_landmark(dict(PROFILE, **{k: value}))

    def test_witness_requirements_cannot_be_replaced_with_motor_counts(self):
        f = self.f
        # The slide image contains no coded mark even when an installer declares an ID.
        profile = dict(PROFILE, slide_id="slide", objective=40)
        for frame in f.frames:
            frame["stage_reference"]["landmark"] = profile
        with self.assertRaisesRegex(ValueError, "field mark"):
            f.fit()
        for frame in f.frames:
            frame["stage_reference"].pop("landmark")
        model = f.fit()
        with self.assertRaisesRegex(ValueError, "slide-unique"):
            recover_stage_shift(
                f.root,
                f.root,
                model,
                [
                    f.frame(i + 6, p)
                    for i, p in enumerate(
                        [(10, 10), (16, 10), (10, 10), (10, 16), (10, 10)]
                    )
                ],
                [0, 0],
            )

    def test_isolated_probe_reversal_custody_and_original_tamper(self):
        f = self.f
        profile = dict(PROFILE, slide_id="slide", objective=40)
        tag = cv2.aruco.generateImageMarker(
            cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), 17, 36
        )
        f.field[68:120, 94:146] = 3350
        f.field[76:112, 102:138] = 600 + 10 * tag.astype(float)

        def capture(index, position, slip=(0, 0)):
            frame = f.frame(index, position, slip)
            frame["stage_reference"]["landmark"] = profile
            return frame

        cal = [
            capture(i, p)
            for i, p in enumerate([(0, 0), (36, 0), (0, 0), (0, 36), (0, 0), (18, 18)])
        ]
        model = calibrate_stage(f.root, f.keys, cal)
        coords = [(15, 15), (25, 15), (15, 15), (15, 25), (15, 15)]

        def sequence():
            return [capture(i + 6, p, (2, 1)) for i, p in enumerate(coords)]

        def recover(frames):
            return recover_stage_shift(f.root, f.root, model, frames, [1, 1])

        good = recover(sequence())["specimen_recovery"]
        self.assertLess(good["qualified_bounds_pulses"][0][1], 37)
        self.assertEqual(len(good["probes"]), 2)
        frames = sequence()
        frames[1] = capture(7, (25, 15), (5, 1))
        with self.assertRaisesRegex(ValueError, "response or reversal|moved relative"):
            recover(frames)
        frames = sequence()
        for frame in frames:
            frame["stage_reference"]["custody"]["revision"] += 1
        with self.assertRaisesRegex(ValueError, "custody"):
            recover(frames)
        frames = sequence()
        frames[1]["stage_reference"]["spindles"]["AX03"]["encoder_edges"] -= 8
        with self.assertRaisesRegex(ValueError, "encoder travel"):
            recover(frames)
        chosen = f.root / good["samples"][0]["original_raw_frame"]
        pixels = np.load(chosen, allow_pickle=False)
        pixels[0, 0] += 1
        np.save(chosen, pixels, allow_pickle=False)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            recover(sequence())


@unittest.skipUnless(ClientSession, "External MCP is required.")
class InstalledManualRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_photographed_relocation_after_manual_motion(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            field, seat, client, rid, origin = await installed_field(
                stack,
                root,
                optical_plant=MarkedSlide,
                instrument_options={"stage_landmark": PROFILE},
                goal="Archive the specimen field, then recover it after a manual stage adjustment.",
            )
            log = stack.enter_context(open(os.devnull, "w"))
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            streams = await stack.enter_async_context(stdio_client(params, errlog=log))
            session = await stack.enter_async_context(ClientSession(*streams))
            await session.initialize()
            captures = []

            async def tool(name, key, *, error=None, **fields):
                args = dict(run_id=rid, key=key, **fields)
                if name != "finish_session":
                    args["reason"] = (
                        "Measure the photographed marked slide within the registered stage limits."
                    )
                response = await session.call_tool(name, args)
                if error:
                    self.assertTrue(response.isError)
                    self.assertIn(error, str(response.content))
                    return response.content[0].text
                self.assertFalse(response.isError, str(response.content)[:1500])
                return response.structuredContent["result"]

            async def photo(label, dx=0, dy=0):
                for axis, delta in (("AX03", dx), ("AX04", dy)):
                    if delta:
                        await tool(
                            "drive_pod", label + axis, axis=axis, pulses=int(delta)
                        )
                result = await tool("capture_stage_reference", label)
                captures.append((rid, label, result))
                return label

            cal = [
                await photo("origin"),
                await photo("x", 40),
                await photo("x-rest", -40),
                await photo("y", dy=40),
                await photo("y-rest", dy=-40),
                await photo("xy", 20, 20),
            ]
            model = (await tool("calibrate_stage", "map", frame_keys=cal))[
                "stage_registration"
            ]
            await tool(
                "finish_session",
                "close",
                summary="Archived independent specimen anchors.",
            )
            async with asyncio.timeout(10):
                while (await client.request("/api/runs"))["runs"][0][
                    "status"
                ] == "running":
                    await asyncio.sleep(0.05)
            previous = rid
            # The independent physical XY translation does not advance either pod encoder.
            field.manual_xy_px = np.array([5.6, 1.7])
            rid = (
                await client.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        backend="installed",
                        cassette=True,
                        goal="Re-use a remembered calibration after a manual off-encoder stage translation.",
                    ),
                )
            )["run"]["id"]
            initial = await photo("manual-rest")
            ref = dict(registration_run=previous, registration_key="map")
            at_rest = field.positions()
            location = (
                await tool("locate_stage_landmark", "locate", frame_key=initial, **ref)
            )["stage_location"]
            np.testing.assert_allclose(
                location["field_offset_xy_px"], field.manual_xy_px, atol=0.5
            )
            self.assertEqual(at_rest, field.positions())
            window = np.asarray(location["qualified_bounds_pulses"])
            for candidate in ([28, 28], [30, 20], [20, 30], [20, 20]):
                self.assertTrue(
                    np.all(window[:, 0] <= candidate)
                    and np.all(candidate <= window[:, 1])
                )
            pair = [initial, await photo("diagonal-check", 8, 8)]
            refused = await tool(
                "plan_stage_shift",
                "old-pose",
                frame_keys=pair,
                delta_x_px=2.0,
                delta_y_px=1.0,
                error="field moved",
                **ref
            )
            correct = [
                await photo("rest", -8, -8),
                await photo("x-check", 10),
                await photo("x-back", -10),
                await photo("y-check", dy=10),
                await photo("y-back", dy=-10),
            ]
            await tool(
                "recover_stage_shift",
                "outside",
                frame_keys=correct,
                delta_x_px=22.0,
                delta_y_px=19.0,
                error="rectangle",
                **ref
            )
            args = dict(frame_keys=correct, delta_x_px=3.3, delta_y_px=2.9, **ref)
            plan = (await tool("recover_stage_shift", "recover", **args))["stage_plan"]
            self.assertEqual(
                (await tool("recover_stage_shift", "recover", **args))["stage_plan"],
                plan,
            )
            proof = plan["specimen_recovery"]
            np.testing.assert_allclose(
                proof["field_offset_xy_px"], field.manual_xy_px, atol=0.5
            )
            self.assertEqual(proof["evidence"], "fixture")
            self.assertEqual(field.positions(), plan["start_pulses"])
            landed = await photo("landed", *plan["relative_pulses"])
            actual = (
                await tool(
                    "verify_stage_shift",
                    "verified",
                    plan_key="recover",
                    observed_frame_key=landed,
                )
            )["stage_result"]
            self.assertEqual(actual["status"], "verified")
            self.assertEqual(actual["landmark_id"], 17)
            # Same texture with the code replaced is ineligible; a same-settings frame alone is insufficient.
            field.scene = field.make_scene(18)
            replacement = [
                await photo("wrong-rest"),
                await photo("wrong-x", 8),
                await photo("wrong-x-back", -8),
                await photo("wrong-y", dy=8),
                await photo("wrong-y-back", dy=-8),
            ]
            wrong = await tool(
                "recover_stage_shift",
                "wrong-landmark",
                frame_keys=replacement,
                delta_x_px=1.0,
                delta_y_px=1.0,
                error="field mark",
                **ref
            )
            await tool(
                "finish_session",
                "complete",
                summary="Confirmed native image displacement and rejected the wrong specimen mark.",
            )
            summaries = []
            target = os.environ.get("TRIACT_STAGE_RECOVERY_REVIEW")
            for run, key, f in captures:
                m = f["sensor"]
                original = (root / "camera" / m["raw"]).read_bytes()
                path = root / "runs" / run / f["raw_frame"]
                self.assertEqual(np.load(path, allow_pickle=False).tobytes(), original)
                self.assertEqual(hashlib.sha256(original).hexdigest(), m["sha256"])
                summaries.append(
                    dict(
                        run=run,
                        key=key,
                        frame_id=m["frame_id"],
                        operation_id=m["operation_id"],
                        sha256=m["sha256"],
                        raw_frame=f["raw_frame"],
                        **field.exposures[m["sha256"]]
                    )
                )
                if target:
                    dest = Path(target) / run
                    for asset in (
                        f["raw_frame"],
                        str(Path(f["raw_frame"]).with_suffix(".json")),
                    ):
                        (dest / asset).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(root / "runs" / run / asset, dest / asset)
            if target:
                receipt = dict(
                    schema="triact.stage-recovery-native/1",
                    evidence="Native controller and SDK camera fixture",
                    registration_run=previous,
                    recovery_run=rid,
                    original_calibration=model,
                    rejected_normal_plan=refused,
                    stationary_location=location,
                    plan=plan,
                    observed=actual,
                    wrong_marker_rejected=wrong,
                    photographs=summaries,
                )
                (Path(target) / "receipt.json").write_text(
                    json.dumps(receipt, indent=2, allow_nan=False) + "\n"
                )
