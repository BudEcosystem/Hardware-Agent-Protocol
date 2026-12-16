"""Exercise the mounted AX07–AX09 optics through the normal native camera rack."""

import asyncio
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from .rack_survey import rack_instrument, SCALE
from .remote_optics import LinkageSettings, port_at, STEP_DEG


class MountedOptics(unittest.IsolatedAsyncioTestCase):
    async def test_native_linkages_and_camera(self):
        asyncio.get_running_loop().set_debug(False)
        with tempfile.TemporaryDirectory() as work:
            async with rack_instrument(
                Path(work), 7, lambda: False, stand="gemko"
            ) as device:
                frames, effects, moves = {}, [], []
                arrays = {}
                scene = device.rack.scene
                scene.world.on_effect(
                    lambda effect: effects.append(asdict(effect))
                    if effect.kind == "remote_linkage"
                    else None
                )

                async def snap(label):
                    frame, pixels, op = await device.snap()
                    arrays[label] = pixels
                    state = await device.observe()
                    frames[label] = dict(
                        frame=frame,
                        camera_operation_id=op["id"],
                        median=float(np.median(pixels)),
                        sha256=hashlib.sha256(pixels.tobytes()).hexdigest(),
                        settings={
                            k: state[k]
                            for k in (
                                "beam_path",
                                "brightness_pct",
                                "iris_pct",
                                "condenser_mm",
                            )
                        },
                    )
                    return frames[label]["median"]

                async def setting(name, value):
                    rec = await device.set_optic(name, value)
                    if "linkage_setting" in rec:
                        moves.append(rec)
                    return rec

                await setting("brightness_pct", 60)
                await setting("condenser_mm", 0)
                dark = await snap("ocular_initial")
                beam = await setting("beam_path", "camera")
                self.assertEqual(beam["arguments"]["pulses"], 42)
                await setting("iris_pct", 20)
                narrow = await snap("camera_narrow")
                await setting("iris_pct", 70)
                open_field = await snap("camera_open")
                self.assertGreater(narrow, dark + 100)
                self.assertGreater(open_field, 2 * narrow)
                await setting("beam_path", "ocular")
                dark_return = await snap("ocular_return")
                self.assertLess(abs(dark_return - dark), 50)
                await setting("beam_path", "camera")
                repeat = await snap("camera_return")
                self.assertLess(abs(repeat - open_field), max(20, 0.02 * open_field))
                height_moves = []
                previous = 0
                for label, h in (
                    ("condenser_lowered", -2),
                    ("condenser_raised", 2),
                    ("condenser_return", 0),
                ):
                    op = await setting("condenser_mm", h)
                    self.assertEqual(
                        op["arguments"]["pulses"],
                        round((h - previous) / SCALE["condenser_mm"]),
                    )
                    self.assertIs(op["result"]["motor_permit"], False)
                    height = op["condenser_setting"]
                    self.assertEqual((height["requested_mm"], height["observed_mm"]), (h, h))
                    self.assertEqual(height["device"], device.camera.descriptor["optics_id"])
                    self.assertEqual(height["property"], "optical_state")
                    self.assertEqual(height["quality"], "valid")
                    self.assertNotIn("observed_mm", op["result"])
                    await snap(label)
                    self.assertEqual(frames[label]["settings"]["condenser_mm"], h)
                    height_moves.append(
                        dict(
                            height_mm=h,
                            starting_height_mm=previous,
                            frame_label=label,
                            operation=op,
                        )
                    )
                    previous = h
                same = await device.set_optic("condenser_mm", 0.003)
                self.assertEqual(same["action"], "read_spindle")
                self.assertNotIn("id", same)
                self.assertEqual(same["condenser_setting"]["requested_mm"], 0.003)
                self.assertEqual(same["condenser_setting"]["observed_mm"], 0)
                for label in ("condenser_lowered", "condenser_raised"):
                    self.assertLess(frames[label]["median"], 0.9 * repeat)
                self.assertLess(
                    abs(frames["condenser_return"]["median"] - repeat), 0.02 * repeat
                )
                # An unseated downstream selector is its own state even when the motor rail is off.
                await device.rack.move("beam_path", -20)
                self.assertFalse(await device.drives_settled())
                with self.assertRaises(RuntimeError):
                    await device.snap()
                await device.rack.move("beam_path", 20)
                self.assertTrue(await device.drives_settled())
                # Challenge each linkage independently. Hold the distal fitting still as the motor turns.
                failed = {}
                for control, target in (("iris_pct", 40), ("beam_path", "ocular")):
                    scene.remote.detached.add(control)
                    with self.assertRaisesRegex(
                        RuntimeError, "failed its independent readback"
                    ) as err:
                        await setting(control, target)
                    ch = device.rack.channels[control]
                    raw = device.rack.fixture.connection.port(
                        int(ch.device[-2:])
                    ).read()
                    self.assertFalse(raw.permit)
                    self.assertEqual(raw.vm_mv, 0)
                    failed[control] = {
                        "reason": str(err.exception),
                        "distal_setting": (await device.observe())[control],
                        "absolute_knob_pulses": ch.position,
                        "vm_mv": raw.vm_mv,
                    }
                    with self.assertRaisesRegex(
                        RuntimeError, "fresh physical reference"
                    ):
                        await setting(control, target)
                # Uncouple the simulated condenser from the motor. A completed move must
                # not produce a height readback when the optical stand stays at zero.
                with patch.object(scene, "apply"):
                    with self.assertRaisesRegex(RuntimeError, "failed its independent readback"):
                        await device.set_optic("condenser_mm", 0.5)
                self.assertEqual((await device.observe())["condenser_mm"], 0)
                self.assertEqual(device.rack.channels["condenser_mm"].position, -50)
                with self.assertRaisesRegex(RuntimeError, "fresh physical reference"):
                    await device.set_optic("condenser_mm", 0)
                self.assertEqual(
                    len({f["frame"] for f in frames.values()}), len(frames)
                )
                for move in moves:
                    self.assertIn(move["id"], [e["cause"] for e in effects])
                    self.assertIs(move["result"]["motor_permit"], False)
                if dest := os.environ.get("TRIACT_LINKAGE_REVIEW"):
                    p = Path(dest)
                    archive = p.with_name("Sensor-frames.npz")
                    np.savez_compressed(archive, **arrays)
                    with np.load(archive, allow_pickle=False) as saved:
                        for label, row in frames.items():
                            self.assertEqual(
                                hashlib.sha256(saved[label].tobytes()).hexdigest(),
                                row["sha256"],
                            )
                            self.assertEqual(
                                float(np.median(saved[label])), row["median"]
                            )
                    p.write_text(
                        json.dumps(
                            dict(
                                source="Simulated Gemko field with compiled pod and hub firmware",
                                native_sha256=device.digest,
                                calibration=device.linkage_settings.registration(),
                                frame_archive=archive.name,
                                archive_sha256=hashlib.sha256(
                                    archive.read_bytes()
                                ).hexdigest(),
                                moves=moves,
                                physical_effects=effects,
                                condenser_tour=dict(
                                    mm_per_pulse=SCALE["condenser_mm"],
                                    shaft_degrees_per_pulse=STEP_DEG,
                                    moves=height_moves,
                                ),
                                frames=frames,
                                detached=failed,
                            ),
                            indent=2,
                            allow_nan=False,
                        )
                        + "\n"
                    )

    def test_integer_stops_and_each_iris_mark(self):
        cfg = LinkageSettings(40)
        self.assertEqual(cfg.windows, {"iris_pct": (-23, 70), "beam_path": (0, 42)})
        self.assertTrue(
            all(
                a < b
                for a, b in zip(
                    list(cfg.iris_marks.values()), list(cfg.iris_marks.values())[1:]
                )
            )
        )
        for mark in np.linspace(20, 100, 401):
            _, actual = cfg.target("iris_pct", mark)
            self.assertLess(abs(mark - actual), 0.8)
        self.assertIsNone(port_at(3.0))
