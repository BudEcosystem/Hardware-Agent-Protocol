"""Read and recover fitted-control observations through the installed HTTP console."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from triAct.firmware.hub.transport import HubPort
from . import test_installed_distal as fixture


def private_dial(rack, axis, pulses):
    # Mechanical stimulus only: change the fixture's independent distal dial.
    # No BHMS motion, motor coordinate, commissioning datum or raw frame is assigned.
    os.pwrite(
        rack.plants[axis].fileno(), int(pulses).to_bytes(8, "little", signed=True), 0
    )


def native_counts(rack, axis):
    # Immutable native command/emission counters remain independent from the dial.
    return tuple(
        int.from_bytes(
            os.pread(rack.plants[axis].fileno(), 8, k * 8), "little", signed=True
        )
        for k in (2, 3)
    )


class ManualUse(unittest.IsolatedAsyncioTestCase):
    cases = {}
    originals = {}

    def evidence(self, root, name, **events):
        if not os.environ.get("TRIACT_MANUAL_DISTAL_ARCHIVE"):
            return
        self.cases[name] = events

        def collect(w):
            if not isinstance(w, dict):
                return
            if h := w.get("sample_sha256"):
                raw = (root / "reader-samples" / (h + ".zip")).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), h)
                self.originals[h] = raw
            for part in w.get("recovery_samples", []):
                collect(part)

        for item in events.values():
            if isinstance(item, list):
                for entry in item:
                    collect(entry)
            else:
                collect(item)

    @classmethod
    def tearDownClass(cls):
        dst = os.environ.get("TRIACT_MANUAL_DISTAL_ARCHIVE")
        if dst and len(cls.cases) == 4:
            with ZipFile(dst, "w", ZIP_DEFLATED) as z:
                z.writestr(
                    "cases.json",
                    json.dumps(
                        {
                            "source": "fixture",
                            "scope": "Public installed HTTP commands, native pod and gateway, independent synthetic dial. Manual spindle edge injected at gateway READ.",
                            "cases": cls.cases,
                        },
                        indent=2,
                        allow_nan=False,
                    )
                    + "\n",
                )
                for h, b in sorted(cls.originals.items()):
                    z.writestr("samples/" + h + ".zip", b)

    async def scenario(self, stack):
        asyncio.get_running_loop().set_debug(False)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        sensor, api, rid = await fixture.InstalledDistalTests.bench(self, stack, root)

        async def cmd(key, action, **params):
            return await api.command(
                rid,
                key,
                action,
                "Inspect fitted control after manual service.",
                **params,
            )

        async def read(key):
            return (await cmd(key, "read"))["state"]

        return root, sensor, cmd, read

    async def test_zero_motion_restore_and_real_distal_displacement(self):
        async with AsyncExitStack() as stack:
            root, sensor, cmd, read = await self.scenario(stack)
            initial = await read("normal")
            base = initial["distal_reader"]["beam_path"]
            self.assertTrue(base["eligible"])
            counters = native_counts(sensor.rack, 8)
            sensor.mode = "occluded"
            missing = (await read("obscured"))["distal_reader"]["beam_path"]
            self.assertEqual(missing["status"], "observation_unavailable")
            self.assertNotIn("sample_sha256", missing)
            sensor.mode = None
            restored = (await read("restored"))["distal_reader"]["beam_path"]
            self.assertEqual(restored["status"], "reconciled")
            self.assertEqual(restored["registered_setting"], base["registered_setting"])
            a, b = restored["recovery_samples"]
            self.assertNotEqual(a["sample_sha256"], b["sample_sha256"])
            self.assertNotEqual(a["operation_id"], b["operation_id"])
            for w in (a, b):
                raw = (
                    root / "reader-samples" / (w["sample_sha256"] + ".zip")
                ).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), w["sample_sha256"])
            self.assertEqual(native_counts(sensor.rack, 8), counters)
            normal = await cmd(
                "do-nothing", "optic", control="beam_path", value="camera"
            )
            self.assertEqual(normal["operation"]["effect"], "none")
            frame = await cmd("capture-after-restoration", "capture")
            self.assertTrue(frame["frame_id"])
            self.assertEqual(native_counts(sensor.rack, 8), counters)

            private_dial(sensor.rack, 8, 5)
            unseated = await read("loose-selector")
            seen = unseated["distal_reader"]["beam_path"]
            self.assertEqual(seen["status"], "physical_shift")
            self.assertAlmostEqual(seen["position"], 2.2)
            self.assertTrue(seen["gateway_state"]["reference_valid"])
            self.assertNotIn("beam_path", unseated["referenced_settings"])
            private_dial(sensor.rack, 8, 0)
            physically_returned = (await read("selector-replaced"))["distal_reader"][
                "beam_path"
            ]
            self.assertEqual(physically_returned["registered_setting"], "camera")
            self.assertFalse(physically_returned["eligible"])
            self.assertEqual(physically_returned["status"], "physical_shift")
            with self.assertRaises(Exception):
                await cmd("no-motion", "optic", control="beam_path", value="ocular")
            with self.assertRaises(Exception):
                await cmd("no-capture", "capture")
            self.assertEqual(native_counts(sensor.rack, 8), counters)
            self.assertEqual(sensor.rack.connection.port(8).read().vm_mv, 0)
            self.evidence(
                root,
                "optical-rest",
                initial=base,
                occluded=missing,
                restored=restored,
                displaced=seen,
                returned=physically_returned,
                specimen_frame=frame["frame_id"],
                native_commanded_emitted_before=counters,
                native_commanded_emitted_after=native_counts(sensor.rack, 8),
            )

    async def test_reversible_band_edge_and_disagreement_on_second_observation(self):
        # Both independently surveyed endpoints remain safe under the universal
        # one-pulse bound. The seated specimen is near the camera band's inner edge.
        register = fixture.registration_for_bench

        def edge_registration(*args):
            block = register(*args)
            cfg = block["distal_reader"]
            path = Path(cfg["registration"])
            r = json.loads(path.read_bytes())
            r["controls"]["beam_path"]["marks"]["camera"]["band"] = [3.185, 3.53]
            path.write_text(json.dumps(r) + "\n")
            cfg["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            return block

        async with AsyncExitStack() as stack:
            with patch.object(fixture, "registration_for_bench", edge_registration):
                root, sensor, cmd, read = await self.scenario(stack)
            anchor = (await read("good-dial"))["distal_reader"]["beam_path"]
            assert anchor["eligible"]
            counters = native_counts(sensor.rack, 8)
            native_sample = sensor.sample

            def uncertain(control, issued):
                result = native_sample(control, issued)
                if control == "beam_path":
                    result["uncertainty"] = 0.02
                return result

            def later_fault(second):
                calls = 0

                def capture(control, issued):
                    nonlocal calls
                    if control == "beam_path":
                        calls += 1
                        if calls == 2:
                            second()
                    return native_sample(control, issued)

                return capture

            def obstruct():
                raise ValueError("Fixture optical fiducial obscured")

            with patch.object(sensor, "sample", uncertain):
                pending = (await read("ambiguous-band"))["distal_reader"]["beam_path"]
                self.assertEqual(pending["status"], "recheck_required")
                self.assertEqual(pending["possible_settings"], ["camera"])
            with patch.object(sensor, "sample", later_fault(obstruct)):
                one = (await read("only-one-valid"))["distal_reader"]["beam_path"]
                self.assertFalse(one["eligible"])
            restored = (await read("two-good"))["distal_reader"]["beam_path"]
            self.assertEqual(restored["status"], "reconciled")
            self.assertEqual(len(restored["recovery_samples"]), 2)
            with patch.object(sensor, "sample", uncertain):
                await read("ambiguous-again")
            with patch.object(
                sensor, "sample", later_fault(lambda: private_dial(sensor.rack, 8, 4))
            ):
                shifted = (await read("shifts-between"))["distal_reader"]["beam_path"]
                self.assertEqual(shifted["status"], "physical_shift")
            private_dial(sensor.rack, 8, 0)
            returned = (await read("replaced"))["distal_reader"]["beam_path"]
            self.assertEqual(returned["status"], "physical_shift")
            self.assertEqual(native_counts(sensor.rack, 8), counters)

            self.evidence(
                root,
                "ambiguous-interval",
                initial=anchor,
                ambiguous=pending,
                single_valid=one,
                restored=restored,
                change_on_second_read=shifted,
                returned=returned,
                native_commanded_emitted_before=counters,
                native_commanded_emitted_after=native_counts(sensor.rack, 8),
            )

    async def test_manual_spindle_and_pending_move_remain_inspectable(self):
        async with AsyncExitStack() as stack:
            root, sensor, cmd, read = await self.scenario(stack)
            await read("initial")
            starting = native_counts(sensor.rack, 7)
            private_dial(sensor.rack, 7, 4)
            native = HubPort.read

            def handwheel(port):
                value = native(port)
                # The native emulator has no electronic input for human torque.
                # Apply one idle spindle edge at the real gateway READ boundary.
                return (
                    replace(value, encoder=value.encoder + 1)
                    if port.number == 7
                    else value
                )

            with patch.object(HubPort, "read", handwheel):
                unreferenced = (await read("turn-released-wheel"))["distal_reader"][
                    "iris_pct"
                ]
                self.assertEqual(unreferenced["status"], "reference_invalid")
                self.assertAlmostEqual(unreferenced["position"], 12)
                self.assertFalse(unreferenced["gateway_state"]["reference_valid"])
                self.assertEqual(unreferenced["encoder_edges"], 1)
            private_dial(sensor.rack, 7, 0)
            returned = (await read("return-wheel"))["distal_reader"]["iris_pct"]
            self.assertFalse(returned["eligible"])
            self.assertEqual(returned["registered_setting"], "42")
            with self.assertRaises(Exception):
                await cmd("no-iris-seek", "optic", control="iris_pct", value=68)
            self.assertEqual(native_counts(sensor.rack, 7), starting)

            self.evidence(
                root,
                "manual-iris-wheel",
                hand_motion=unreferenced,
                returned=returned,
                native_commanded_emitted_before=starting,
                native_commanded_emitted_after=native_counts(sensor.rack, 7),
            )

    async def test_interrupted_selector_marker_survives_good_images(self):
        async with AsyncExitStack() as stack:
            root, sensor, cmd, read = await self.scenario(stack)
            await read("initial")
            sensor.mode = "detached"
            with self.assertRaisesRegex(Exception, "progress"):
                await cmd("interrupted", "optic", control="beam_path", value="ocular")
            file = next(root.rglob("distal-state/*/AX08.json"))
            pending = file.read_bytes()
            attempted = native_counts(sensor.rack, 8)
            self.assertGreater(attempted[0], 0)
            observations = []
            for i in range(2):
                state = (await read("quarantined" + str(i)))["distal_reader"][
                    "beam_path"
                ]
                self.assertEqual(state["status"], "motion_quarantine")
                self.assertEqual(state["registered_setting"], "camera")
                self.assertIn("sample_sha256", state)
                observations.append(state)
            self.assertEqual(file.read_bytes(), pending)
            with self.assertRaisesRegex(Exception, "quarantin"):
                await cmd("no-clear", "optic", control="beam_path", value="camera")
            self.assertEqual(native_counts(sensor.rack, 8), attempted)
            self.assertEqual(json.loads(pending)["phase"], "motion-started")
            self.evidence(
                root,
                "interrupted-motion",
                observations=observations,
                request_key=json.loads(pending)["request_key"],
                preserved_marker_sha256=hashlib.sha256(pending).hexdigest(),
                issued_before_inspection=attempted,
                native_commanded_emitted_after=native_counts(sensor.rack, 8),
            )


if __name__ == "__main__":
    unittest.main()
