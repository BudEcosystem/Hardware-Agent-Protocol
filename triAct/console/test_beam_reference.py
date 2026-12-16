"""Opt-in AX08 stops, unavailable witnesses and load faults through the compiled rack."""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest

from .beam_reference import ROOT, registration, validate_step_budget
from .rack_survey import rack_instrument
from .remote_optics import CAMERA_MM
from triAct.firmware.hub.load_fixture import load_profiles, plant_snapshot


class BeamReferenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def record(self, name, rec):
        dest = os.environ.get("TRIACT_BEAM_REFERENCE_FAULTS")
        if dest:
            path = Path(dest)
            path.mkdir(exist_ok=True, parents=True)
            (path / (name + ".json")).write_text(json.dumps(rec, indent=2) + "\n")

    async def test_faults(self):
        base = load_profiles(ROOT / "load.json")[8]
        stalled = replace(base, motor_start_mNm=0.001, motor_running_mNm=0.001)
        for label, loads in (
            ("detached", {}),
            ("stalled", {8: stalled}),
            ("lost_witness", {}),
            ("unseated_after_departure", {}),
        ):
            with self.subTest(label=label):
                async with rack_instrument(
                    self.root / label,
                    7,
                    None,
                    stand="gemko",
                    beam_reference=True,
                    drive_loads=loads,
                ) as dev:
                    scene = dev.rack.scene
                    if label == "detached":
                        scene.remote.detached.add("beam_path")
                    port = dev.rack.channels["beam_path"]
                    original = dev.rack.move
                    history = []

                    async def watch(*args, **kw):
                        result = await original(*args, **kw)
                        mm = scene.remote.output["beam_path"]
                        assert 0 <= mm <= CAMERA_MM
                        history.append(
                            {
                                "operation": result.get("id"),
                                "motor": result["result"]["absolute_pulses"],
                                "released_spindle": result["result"]["encoder_edges"],
                                "pushrod_mm_verifier_only": mm,
                            }
                        )
                        if label == "lost_witness" and len(history) == 10:

                            def broken():
                                raise RuntimeError("Independent sensor disconnected")

                            scene.scope.beam_selector_read = broken
                        if label == "unseated_after_departure" and len(history) == 10:
                            # An independent assignment in the test plant holds the slider
                            # at its current transit pose, while spindle/readback keep moving.
                            scene.remote.detached.add("beam_path")
                        return result

                    dev.rack.move = watch
                    with self.assertRaises(Exception) as exc:
                        await dev.set_optic("beam_path", "camera")
                    n = len(history)
                    with self.assertRaisesRegex(RuntimeError, "reference"):
                        await dev.set_optic("beam_path", "ocular")
                    with self.assertRaisesRegex(RuntimeError, "reference"):
                        await dev.snap()
                    self.assertEqual(len(history), n)
                    physical = plant_snapshot(port.plant)
                    raw = dev.rack.fixture.connection.port(8).read()
                    self.assertEqual((raw.permit, raw.vm_mv), (False, 0))
                    self.assertFalse(dev.beam_reference.memory.path.exists())
                    self.assertLessEqual(physical["emitted_steps"], 46)
                    if label == "stalled":
                        self.assertGreater(physical["stalled_steps"], 0)
                    if label == "lost_witness":
                        self.assertEqual(n, 10)
                    if label == "detached":
                        self.assertEqual(n, 7)
                    if label == "unseated_after_departure":
                        self.assertEqual(n, 46)
                    self.record(
                        label,
                        dict(
                            reason=str(exc.exception),
                            released_steps=history,
                            endpoint_motor_off_mv=raw.vm_mv,
                            plant_verification_only=physical,
                        ),
                    )

    async def test_wrong_memory_and_identity(self):
        async with rack_instrument(
            self.root / "memory", 7, None, stand="gemko", beam_reference=True
        ) as dev:
            r = dev.beam_reference
            r.memory.path.write_text(
                json.dumps(
                    {"fingerprint": r.key, "directional_arrivals": {"camera": 2}}
                )
            )
            with self.assertRaisesRegex(RuntimeError, "Stored AX08 arrival"):
                await dev.set_optic("beam_path", "camera")
            self.assertEqual(
                plant_snapshot(dev.rack.channels["beam_path"].plant)["emitted_steps"], 0
            )
            r.memory.path.unlink()
            r.profile = {**r.profile, "uid": "0" * 24}
            with self.assertRaisesRegex(RuntimeError, "identity"):
                await dev.set_optic("beam_path", "camera")
            self.assertEqual(
                plant_snapshot(dev.rack.channels["beam_path"].plant)["emitted_steps"], 0
            )

    async def test_sensor_unseated_before_capture(self):
        async with rack_instrument(
            self.root / "unseat", 7, None, stand="gemko", beam_reference=True
        ) as dev:
            scene = dev.rack.scene
            scene.remote.output["beam_path"] = CAMERA_MM / 2
            with self.assertRaisesRegex(RuntimeError, "seated"):
                await dev.snap()
            with self.assertRaisesRegex(RuntimeError, "settled optical port"):
                await dev.set_optic("beam_path", "camera")
            self.assertEqual(
                plant_snapshot(dev.rack.channels["beam_path"].plant)["emitted_steps"], 0
            )

    async def test_default_envelope(self):
        from .installed import reading

        async with rack_instrument(
            self.root / "default", 7, None, stand="gemko"
        ) as dev:
            ch = dev.rack.channels["beam_path"]
            state = await reading(ch.client, ch.device, "commissioned_state")
            self.assertIsNone(dev.beam_reference)
            self.assertEqual([state["lower"], state["upper"]], [0, 42])
        self.assertEqual(registration()["motor_window"], [-2, 46])

    async def test_sensor_and_gateway_epochs_before_command(self):
        from unittest.mock import patch

        for kind in (
            "motor_restart",
            "replayed_optical_sequence",
            "optical_restart",
            "unexpected_seat",
        ):
            with self.subTest(kind=kind):
                async with rack_instrument(
                    self.root / kind, 7, None, stand="gemko", beam_reference=True
                ) as dev:
                    ch = dev.rack.channels["beam_path"]
                    optical = kind != "motor_restart"
                    client = (
                        dev.camera.clients[dev.descriptor["optics_id"]]
                        if optical
                        else ch.client
                    )
                    prop = "beam_selector_seat" if optical else "commissioned_state"
                    read = client.properties_read
                    count = 0
                    prior = None

                    async def fault(ident, field, **kw):
                        nonlocal count, prior
                        reply = await read(ident, field, **kw)
                        if field != prop:
                            return reply
                        count += 1
                        # Initial, pulse 1 pre/post, pulse 2 pre/post, pulse 3 pre.
                        if count == 6:
                            if kind == "replayed_optical_sequence":
                                return prior
                            obs = reply.observation
                            changed = (
                                {"value": "camera"}
                                if kind == "unexpected_seat"
                                else {"epoch": obs.epoch + "-restarted"}
                            )
                            return reply.model_copy(
                                update={"observation": obs.model_copy(update=changed)}
                            )
                        prior = reply
                        return reply

                    with patch.object(client, "properties_read", fault):
                        with self.assertRaises(RuntimeError) as exc:
                            await dev.set_optic("beam_path", "camera")
                    plant = plant_snapshot(ch.plant)
                    self.assertEqual(plant["emitted_steps"], 2)
                    self.assertFalse(dev.beam_reference.memory.path.exists())
                    self.assertTrue(dev.beam_reference.failed)
                    self.record(
                        kind,
                        dict(
                            reason=str(exc.exception),
                            emitted_steps=2,
                            vm_off_mv=dev.rack.fixture.connection.port(8).read().vm_mv,
                        ),
                    )

    async def test_calibration_survives_restart_without_assuming_pose(self):
        memory = self.root / "cal"
        reports = []
        for i in range(2):
            async with rack_instrument(
                self.root / f"session{i}",
                7,
                None,
                stand="gemko",
                beam_reference=True,
                calibration_dir=memory,
            ) as dev:
                outbound = await dev.set_optic("beam_path", "camera")
                key = outbound["beam_reference"]["identity"]
                actual = outbound["beam_reference"]["previous_arrival"]
                self.assertEqual(actual, None if i == 0 else 46)
                self.assertEqual(outbound["beam_reference"]["before"]["port"], "ocular")
                reports.append(
                    dict(
                        identity=key,
                        observed_at_start="ocular",
                        prior_arrival=actual,
                        operation=outbound["id"],
                        optical_epoch=outbound["beam_reference"]["before"]["epoch"],
                    )
                )
                if i == 0:
                    await dev.set_optic("beam_path", "ocular")
                self.assertEqual(
                    dev.beam_reference.memory.read()["directional_arrivals"],
                    {"camera": 46, "ocular": -2},
                )
        self.assertEqual(reports[0]["identity"], reports[1]["identity"])
        self.assertNotEqual(reports[0]["optical_epoch"], reports[1]["optical_epoch"])
        self.record(
            "persistence",
            {
                "sessions": reports,
                "memory": json.loads(next(memory.rglob("*.json")).read_text()),
            },
        )

    def test_adverse_stop_and_error_budgets(self):
        profile = registration()
        validate_step_budget(
            {**profile, "dynamic_overshoot_mm": 0.01, "boundary_uncertainty_mm": 0.005}
        )
        for adverse in (
            dict(dynamic_overshoot_mm=0.02, boundary_uncertainty_mm=0.005),
            dict(physical_stop_beyond_seat_centre_mm=0.06),
            dict(dynamic_overshoot_mm=-0.05),
            dict(boundary_uncertainty_mm=float("nan")),
        ):
            with (
                self.subTest(adverse=adverse),
                self.assertRaisesRegex(ValueError, "miss the optical seat"),
            ):
                validate_step_budget({**profile, **adverse})
