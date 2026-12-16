"""Compiled dry-field focus corridor. The camera, clearance contact and park fork follow physical Z."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np

from triAct.firmware.test_gateway_play import LOAD
from triAct.stage_datum.fixture import camera_pose, raster
from .test_field_optics import installed_field
from .test_stage_position import navigation_setup
from .test_stage_recovery import MarkedSlide
from .field_focus import FieldScope


def focus_count(field):
    # First native qword is the physical downstream knob coordinate for either plant variant.
    return int.from_bytes(
        os.pread(field.rack.plants[1].fileno(), 8, 0), "little", signed=True
    )


def physical_z(field):
    return -2.27 + 0.004 * focus_count(field)


async def mount_field_focus(stack, root, field, config):
    """Attach compiled FHQ1/FPQ1 and independent loader contacts to a commissioned native XY station."""
    s = import_module("triAct.firmware.focus-sensor.test_sensor")

    def station():
        z = physical_z(field)
        return np.clip((-2.75 - z) / 0.5, 0, 1), -3.52 <= z <= -2.22

    station_rack = s.Rack(s.build_wire(root), station)
    stack.callback(station_rack.close)
    field.focus_rack = station_rack
    contacts = field.contact_fixture

    async def clearance():
        last = None
        while True:
            # Separate transfer-safe mechanism, with a different trip threshold from the park switch.
            value = -3.60 <= physical_z(field) <= -2.235
            if value != last:
                contacts.switch(
                    on="stage_safe" if value else "", off="" if value else "stage_safe"
                )
                last = value
            await asyncio.sleep(0.002)

    task = asyncio.create_task(clearance())

    async def close_clearance():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    stack.push_async_callback(close_clearance)

    # All six photo targets follow the stage lift. Independent projection keeps both
    # fixed-marker and carriage-marker image changes in the original JPEG evidence.
    acq = field.datum_camera.acquisition

    def capture_plane(issued):
        buffers, frames = [], []
        rot, trans = camera_pose()
        for _ in range(2):
            started = time.monotonic_ns()
            delta_z = physical_z(field) + 2.27
            pose = rot, trans + cv2.Rodrigues(rot)[0] @ np.array([0, 0, delta_z])
            data = raster(acq.profile, acq.position(), acq.rng, pose=pose)
            buffers.append(
                dict(
                    timestamp_ns=started,
                    finished_ns=time.monotonic_ns(),
                    jpeg_sha256=hashlib.sha256(data).hexdigest(),
                )
            )
            frames.append(data)
        return frames, dict(backend="projected-jpeg-fixture", buffers=buffers)

    acq.capture = capture_plane
    now = time.time()
    cal = s.W.Calibration(
        s.UID,
        "fixture-stand",
        "stage-clamp-A",
        2400,
        0,
        now - 10,
        now + 3600,
        "a" * 64,
        "b" * 64,
    )
    reader = stack.enter_context(s.W.FocusWitness(station_rack.tty, s.UID, cal))
    server = s.E.build_server(reader, root / "focus-service")
    stack.push_async_callback(server.close)
    address = "unix:" + str(root / "focus.sock")
    listener = await server.listen(address)
    stack.push_async_callback(listener.close)
    grid = [i / 20 for i in range(-130, 51)]

    def sweep(points):
        return [[z, "inside" if -3.52 <= z <= -2.22 else "outside"] for z in points]

    survey = dict(
        schema="triact.focus-park/1",
        evidence="fixture",
        station_id="focus-station",
        qualification_id="field-switch-1",
        gauge_id="fixture-Z-gauge",
        uid=s.UID,
        scope_id=cal.scope_id,
        mount_id=cal.mount_id,
        surveyed_utc=now - 1,
        expires_utc=now + 3600,
        uncertainty_mm=0.02,
        rising=sweep(grid),
        falling=sweep(grid[::-1]),
    )
    path = root / "focus-park.json"
    path.write_text(json.dumps(survey))
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return dict(
        focus_reference=dict(
            endpoint=address,
            uid=s.UID,
            boot=f"{77:016x}",
            scope_id=cal.scope_id,
            mount_id=cal.mount_id,
            calibration_id=cal.revision,
        ),
        park_survey=dict(path=path.name, sha256=sha),
        focus_home=dict(
            axis="AX01",
            qualification_id=survey["qualification_id"],
            park_station_id=survey["station_id"],
            calibration_id=cal.revision,
            stage_sign=1,
            encoder_sign=1,
            coarse_pulses=20,
            fine_pulses=5,
            min_mm_per_pulse=0.00395,
            max_mm_per_pulse=0.00405,
            directional_slack_mm=0.004,
            stop_allowance_mm=0.0001,
            objective_axis_position=0,
        ),
        camera_focus=dict(
            qualification_id="fitted-field-dry-10",
            slide_ids=["ruled-reference"],
            dry_objective=10,
            coarse_axis_position=0,
            focus_window_pulses=[20, 60],
            step_pulses=10,
            max_path_mm=0.48,
            max_mm_per_pulse=0.00405,
            stop_allowance_mm=0.0001,
            encoder_sign=1,
            settle_ms=13,
            field_travel=dict(
                stage_travel_sha256=config["stage_travel_sha256"],
                park_survey_sha256=sha,
                xy_window_mm=[[-8.0, 8.0], [-6.0, 6.0]],
                park_axis_position=0,
                axial_projection_error_mm=0.015,
                stationary_tolerance_mm=0.50,
            ),
        ),
    )


class FocusedRuling(MarkedSlide):
    def __call__(self, seq):
        image = np.frombuffer(super().__call__(seq), "<u2").reshape(
            self.size, self.size
        )
        # Test optical bench's dry plane. The focus algorithm only receives the raw images.
        sigma = 0.45 + abs(focus_count(self) - 40) * 0.115
        return (
            np.rint(cv2.GaussianBlur(image.astype("float32"), (0, 0), sigma))
            .astype("<u2")
            .tobytes()
        )


class FieldFocusBench(unittest.IsolatedAsyncioTestCase):
    async def test_carriage_error_and_motion_can_withhold_focus_inside_nominal_rectangle(
        self,
    ):
        reader = SimpleNamespace(measure=AsyncMock())
        device = SimpleNamespace(
            metrology=reader, conf={"park_survey": {"expires_utc": time.time() + 60}}
        )
        scope = FieldScope(
            SimpleNamespace(device=device),
            dict(
                park_axis_position=0,
                axial_projection_error_mm=0.015,
                stationary_tolerance_mm=0.50,
                xy_window_mm=[[-1, 1], [-1, 1]],
            ),
        )
        scope.limits = dict(settled_drift=0.004, max_observation_age_ms=2000)

        async def observe(x, seq, age=0, uncertainty=0.2):
            reader.measure.return_value = dict(
                archive=f"{seq}.zip",
                stage=dict(
                    x_mm=x,
                    y_mm=0.0,
                    uncertainty_mm=uncertainty,
                    sequence=seq,
                    sample_sha256=f"{seq:064x}",
                    started_monotonic_ns=time.monotonic_ns() - age,
                ),
            )
            return await scope.photograph("fixture input")

        with self.assertRaisesRegex(ValueError, "boundary"):
            await observe(
                0.80, 0
            )  # point lies inside the range; its complete bound crosses the edge
        with self.assertRaisesRegex(ValueError, "tolerance"):
            await observe(0.0, 0, uncertainty=0.26)
        await observe(0.0, 1)
        with self.assertRaisesRegex(ValueError, "did not advance"):
            await observe(0.0, 1)
        with self.assertRaisesRegex(ValueError, "Carriage moved"):
            await observe(0.10, 2)
        with self.assertRaisesRegex(ValueError, "expired"):
            await observe(0.02, 3, age=2_200_000_000)

    async def test_referred_carriage_unreferenced_x_image_then_park(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            load = replace(
                LOAD, period_ms=4, backlash_pulses=2, upstream_backlash_pulses=1
            )
            field, _, client, run, _ = await installed_field(
                stack,
                root,
                optical_plant=FocusedRuling,
                instrument_options=mount_field_focus,
                stage_navigation_setup=navigation_setup,
                drive_loads={3: load, 4: load},
                clutch_axes=(3, 4),
            )

            async def action(name, key, **fields):
                return await client.command(
                    run,
                    key,
                    name,
                    "Verify the dry field under measured XY and Z.",
                    **fields,
                )

            rack = field.rack
            rack.set_clutch(3, "released", hand_pulses=8)
            await asyncio.sleep(0.04)
            rack.set_clutch(3, "engaged")
            await asyncio.sleep(0.04)
            before = await action(
                "position_stage", "land", x_mm=0.72, y_mm=-0.36, tolerance_mm=0.36
            )
            self.assertGreater(before["stage_position"]["pulses_issued"], 0)
            field.focus_rack.fault = "open_park"
            with self.assertRaisesRegex(ValueError, "park switch|contact"):
                await action("autofocus", "open-park")
            self.assertEqual(focus_count(field), 0)
            self.assertEqual(rack.connection.info().active, 0)
            focused = (await action("autofocus", "focus"))["autofocus_receipt"]
            self.assertEqual(focused["status"], "focused")
            self.assertEqual(focused["best_position_pulses"], 40)
            self.assertEqual(focus_count(field), 40)
            self.assertFalse(focused["initial_spindles"]["AX03"]["reference_valid"])
            self.assertNotIn("absolute_pulses", focused["final_spindles"]["AX03"])
            self.assertEqual(len(focused["samples"]), 8)
            self.assertGreater(len(focused["carriage_photographs"]), 16)
            self.assertTrue(focused["contact_checks"][0]["parked"])
            self.assertFalse(focused["contact_checks"][-1]["loader_stage_safe"])
            prior_y = os.pread(rack.plants[4].fileno(), 8, 0)
            with self.assertRaisesRegex(ValueError, "park|clearance"):
                await action("drive", "blocked-raw", axis="AX04", pulses=10)
            self.assertEqual(os.pread(rack.plants[4].fileno(), 8, 0), prior_y)
            with self.assertRaisesRegex(ValueError, "park|clearance|registered loader"):
                await action(
                    "position_stage", "blocked", x_mm=1.3, y_mm=0.5, tolerance_mm=0.36
                )
            parked = (await action("park_field_focus", "park"))["focus_park_receipt"]
            self.assertTrue(parked["park"]["loader_stage_safe"])
            self.assertTrue(parked["park"]["witness"]["in_band"])
            self.assertEqual(focus_count(field), 0)
            self.assertTrue(
                all(
                    not m["receipt"]["motor_permit"]
                    and m["receipt"]["vm_off_mv"] < 1000
                    for m in focused["moves"] + parked["moves"]
                )
            )
            again = (await action("park_field_focus", "park-again"))[
                "focus_park_receipt"
            ]
            self.assertEqual(again["moves"], [])
            self.assertEqual(rack.connection.info().active, 0)
            if folder := os.getenv("TRIACT_FIELD_FOCUS_REVIEW"):
                path = Path(folder)
                path.mkdir(parents=True, exist_ok=True)
                receipt = dict(
                    evidence="compiled stand controllers, compiled independent focus reader, physically coupled synthetic Z and XY images",
                    stage_waypoint=before["stage_position"],
                    focused=focused,
                    parked=parked,
                    repeated_park=again,
                    fault_refusals=[
                        "open park contact before AX01",
                        "metric and raw XY while out of park",
                    ],
                    captured_calibration_assumptions="4.0 µm per AX01 pulse, independent park and transfer switch thresholds, no actual microscope calibration",
                )
                (path / "focus-transition.json").write_text(
                    json.dumps(receipt, indent=2) + "\n"
                )
