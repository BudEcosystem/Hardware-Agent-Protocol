import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from triAct.console.micrometer import Calibration, Job, JobCancelled
from triAct.console.cassette import park
from triAct.console.rack_survey import rack_instrument
from triAct.console.rack_cassette import CassettePlant, run_rack_cassette_job
from triAct.console.slide_loader import GRIP, SLOT, STAGE
from triAct.console.stand_optics import AXES


class NativeCassette(unittest.TestCase):
    def test_same_session_custody_nine_axes_and_terminal_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            events = []
            result = run_rack_cassette_job(root, events.append)
            self.assertEqual(
                result, json.loads((root / "measurement.json").read_text())
            )
            transfer = result["transfer"]
            self.assertEqual(transfer["final_owner"], SLOT)
            self.assertEqual(
                [(e["before"], e["after"]) for e in transfer["ledger_events"]],
                [(SLOT, GRIP), (GRIP, STAGE), (STAGE, GRIP), (GRIP, SLOT)],
            )
            for entry in transfer["ledger_events"]:
                self.assertEqual(
                    (entry["x_mm"], entry["y_mm"]),
                    (-80, -144)
                    if SLOT in (entry["before"], entry["after"])
                    else (0, -32),
                )
            receipts = transfer["receipts"]
            self.assertEqual(len(set(r["boot"] for r in receipts)), 1)
            self.assertEqual([r["direction"] for r in receipts], ["load", "return"])
            self.assertTrue(all(r["reported_landed"] for r in receipts))
            self.assertEqual([len(r["phases"]) for r in receipts], [14, 15])
            self.assertLess(transfer["empty_after"]["std_counts"], 30)
            motors = {
                e["operation"]["pod_axis"]
                for e in events
                if e.get("operation", {}).get("pod_axis")
            }
            self.assertEqual(motors, set(AXES.values()))
            self.assertEqual(len([e for e in events if e["kind"] == "measurement"]), 1)
            self.assertTrue(48 <= result["value"] <= 55)

    def test_every_loaded_shelf_with_physical_index_contacts(self):
        async def exchange(root, source):
            root.mkdir()
            sensors = root / "contacts"
            actuators = root / "outputs"
            async with rack_instrument(
                root,
                7,
                None,
                cassette=True,
                loader_sensors=sensors,
                loader_actuators=actuators,
            ) as device:
                plant = CassettePlant(
                    device, root, sensors, actuators, slot_number=source
                )
                await plant.witness_setup()
                job = Job(
                    device,
                    root,
                    lambda event: None,
                    None,
                    Calibration(root / "memory", await device.fingerprint()),
                )
                await park(job)
                initial = plant.snapshot()
                for direction in ("load", "return"):
                    cur = plant.snapshot()
                    _, _ = await device.camera.invoke(
                        "loader-1",
                        "transfer_native",
                        {
                            "direction": direction,
                            "slide_id": "gauge",
                            "slot_number": source,
                            "expected_tick": cur["tick"],
                        },
                    )
                self.assertEqual(plant.snapshot()["slots"], initial["slots"])
                self.assertEqual(
                    plant.ledger_events[-1]["after"], f"cassette_slot_{source:02d}"
                )
                self.assertEqual(
                    plant.index_trace[-1],
                    dict(
                        lift_z_mm=(4 - source) * 7.5,
                        one_hot=1 << (source - 1),
                        braked=True,
                        brake_free=False,
                    ),
                )
                self.assertTrue(
                    all(x["one_hot"] == 0 for x in plant.index_trace
                        if x["lift_z_mm"] not in plant.heights.values())
                )
                if source != 4:
                    self.assertTrue(any(not x["brake_free"] and not x["braked"]
                                        for x in plant.index_trace))
                self.assertEqual(plant.receipts[0]["slot"], source)

        with tempfile.TemporaryDirectory() as tmp:
            for source in range(1, 7):
                with self.subTest(slot=source):
                    asyncio.run(exchange(Path(tmp) / str(source), source))

    def test_three_materials_share_one_commissioned_session(self):
        async def exercise(root):
            root.mkdir()
            sensors = root / "contacts"
            outputs = root / "outputs"
            async with rack_instrument(
                root,
                7,
                None,
                cassette=True,
                loader_sensors=sensors,
                loader_actuators=outputs,
            ) as device:
                plant = CassettePlant(device, root, sensors, outputs)
                await plant.witness_setup()
                job = Job(
                    device,
                    root,
                    lambda event: None,
                    None,
                    Calibration(root / "memory", await device.fingerprint()),
                )
                await park(job)
                seen = []
                plant.on_phase = lambda phase, state: seen.append((phase, state))

                async def use(direction, slide, shelf, tick=None):
                    value, _ = await device.camera.invoke(
                        "loader-1",
                        "transfer_native",
                        {
                            "direction": direction,
                            "slide_id": slide,
                            "slot_number": shelf,
                            "expected_tick": plant.tick if tick is None else tick,
                        },
                    )
                    return value

                initial = plant.snapshot()
                for shelf in (2, 6, 4):
                    slide = plant.registered[shelf - 1]
                    with self.assertRaises(RuntimeError):
                        await use("load", slide, 3)
                    self.assertFalse(device.rack.fixture.connection.info().active)
                    loaded = await use("load", slide, shelf)
                    self.assertEqual(loaded["stage"], slide)
                    self.assertEqual(
                        loaded["gauge_owner"], STAGE if slide == "gauge" else SLOT
                    )
                    at_stage = plant.tick
                    for args in [
                        ("return", slide, 1, at_stage),
                        ("load", plant.registered[0], 1, at_stage),
                        ("return", slide, shelf, at_stage - 1),
                    ]:
                        with self.assertRaises(RuntimeError):
                            await use(*args)
                    self.assertEqual(plant.tick, at_stage)
                    self.assertEqual(plant.snapshot()["stage"], slide)
                    self.assertEqual(
                        (await use("return", slide, shelf))["slots"], initial["slots"]
                    )
                self.assertEqual(
                    [m["slide_id"] for m in plant.ledger_events],
                    [name for i in (2, 6, 4) for name in [plant.registered[i - 1]] * 4],
                )
                self.assertTrue(any(s["gripper"] == "blank-02" for _, s in seen))

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(exercise(Path(tmp) / "run"))

    def test_cancel_after_pickup_keeps_gripper_custody_and_inhibits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"

            def cancel():
                try:
                    state = json.loads((root / "loader-state.json").read_text())
                except FileNotFoundError:
                    return False
                return state["gauge_owner"] == GRIP

            with self.assertRaises(JobCancelled):
                run_rack_cassette_job(root, lambda e: None, cancel=cancel)
            state = json.loads((root / "loader-state.json").read_text())
            self.assertEqual(state["gauge_owner"], GRIP)
            self.assertEqual(state["stage"], "")
            self.assertEqual(state["gripper"], "gauge")
            self.assertFalse((root / "measurement.json").exists())
            self.assertEqual((root / "loader-output.txt").read_text().split()[0], "0")


if __name__ == "__main__":
    unittest.main()
