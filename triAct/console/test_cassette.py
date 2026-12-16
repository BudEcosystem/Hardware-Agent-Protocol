"""Verify custody, real BHMS operations, interruption and the reviewed Blender path."""

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import numpy as np

from .cassette import advance, loader_state, run_cassette_job
from .micrometer import JobCancelled
from .micrometer_bench import CassetteWorld, Instrument, bench
from .micrometer_vision import observe
from .slide_loader import (
    CYCLE,
    GRIP,
    LOADER,
    PICK,
    REVIEW,
    ROUTE,
    SLOT,
    STAGE,
    STAGED,
    owner,
    pose,
)


class CassetteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_round_trip_custody_and_camera(self):
        events = []
        r = run_cassette_job(self.root, events.append)
        self.assertEqual(r["value"], 49)
        self.assertEqual(r["measurement_state"]["objective"], 20)
        self.assertEqual(r["transfer"]["terminal_state"]["objective"], 10)
        rows = [e["loader"] for e in events if "loader" in e]
        changes = [
            (row["frame"], row["gauge_owner"])
            for i, row in enumerate(rows)
            if i == 0 or row["gauge_owner"] != rows[i - 1]["gauge_owner"]
        ]
        self.assertEqual(
            changes, [(164, SLOT), (196, GRIP), (295, STAGE), (295, GRIP), (138, SLOT)]
        )
        for row in rows:
            items = [x for x in row["slots"] + [row["stage"], row["gripper"]] if x]
            self.assertEqual(len(set(items)), len(items))
            self.assertEqual(len(items), 6)
        self.assertEqual(rows[-1]["tick"], CYCLE)
        self.assertEqual(rows[0]["slots"], rows[-1]["slots"])
        files = {
            e["frame"]: self.root / e["raw_frame"]
            for e in events
            if e["kind"] == "frame"
        }
        for key in ("empty_before", "empty_after"):
            img = np.load(files[r["transfer"][key]["frame"]])
            self.assertLess(abs(img.mean() - (200 + 3600 * 0.90)), 1)
            with self.assertRaises(ValueError):
                observe(img)
        focused = np.load(files[r["frame"]])
        pixels = observe(focused)
        self.assertAlmostEqual(
            pixels["spacing_px"] * 10 / pixels["pitch_px"], r["value"], places=2
        )
        logged = json.loads((self.root / "loader-state.json").read_text())
        self.assertEqual(logged, rows[-1])

    def test_wrong_slide_stale_command_park_and_occupied_stage(self):
        worlds = []

        def factory(*a, **kw):
            w = CassetteWorld(*a, **kw)
            worlds.append(w)
            return w

        async def exercise():
            with patch("triAct.console.micrometer_bench.CassetteWorld", factory):
                async with (
                    bench(self.root, 7, cassette=True) as desc,
                    Instrument.connect(desc) as d,
                ):
                    fields = dict(
                        slide_id="gauge",
                        slot_number=4,
                        direction="load",
                        expected_tick=0,
                    )
                    for bad in (
                        dict(slide_id="blank-01"),
                        dict(slot_number=5),
                        dict(direction="return"),
                        dict(expected_tick=1),
                    ):
                        with self.assertRaises(RuntimeError):
                            await d.invoke(LOADER, "advance", fields | bad)
                    w = worlds[0]
                    w.ledger.move("blank-01", STAGE, None)
                    with self.assertRaisesRegex(RuntimeError, "occupancy interlock"):
                        await advance(d, "load", 0)
                    self.assertEqual((await loader_state(d))["stage"], "blank-01")
                    w.ledger.move("blank-01", "cassette_slot_01", None)
                    await d.objective(20)
                    with self.assertRaisesRegex(RuntimeError, "Park stage"):
                        await advance(d, "load", 0)
                    await d.objective(10)
                    await d.turn("stage_x_knob", 0.03)
                    with self.assertRaisesRegex(RuntimeError, "Park stage"):
                        await advance(d, "load", 0)
                    self.assertEqual((await loader_state(d))["tick"], 0)

        asyncio.run(exercise())

    def test_cancel_operation_midstroke_and_resume_checkpoint(self):
        held = None

        async def exercise():
            nonlocal held

            def clocked(*a, **kw):
                return CassetteWorld(*a, mode="realtime", **kw)

            with patch("triAct.console.micrometer_bench.CassetteWorld", clocked):
                async with (
                    bench(self.root / "a", 7, cassette=True) as desc,
                    Instrument.connect(desc) as d,
                ):
                    cur = await loader_state(d)
                    while cur["tick"] < PICK:
                        cur = (await advance(d, "load", cur["tick"]))[0]
                    c = d.clients[LOADER]
                    key = uuid4().hex
                    args = dict(
                        direction="load",
                        slide_id="gauge",
                        slot_number=4,
                        expected_tick=PICK,
                    )
                    op = (
                        await c.actions_invoke(
                            LOADER, "advance", args, operation_key=key, wait_ms=0
                        )
                    ).operation
                    for _ in range(60):
                        if (await loader_state(d))["tick"] > PICK:
                            break
                        await asyncio.sleep(0.01)
                    await c.operations_cancel(op.operation_id, reason="operator hold")
                    outcome = (await c.operations_wait(op.operation_id, 5000)).operation
                    self.assertEqual(outcome.state, "canceled")
                    held = await loader_state(d)
                    self.assertGreater(held["tick"], PICK)
                    self.assertEqual(held["gripper"], "gauge")
                    replay = (
                        await c.actions_invoke(
                            LOADER, "advance", args, operation_key=key, wait_ms=500
                        )
                    ).operation
                    self.assertEqual(replay.operation_id, outcome.operation_id)
                    self.assertEqual(held, await loader_state(d))
                    for action in (
                        d.snap(),
                        d.turn("stage_x_knob", 0.01),
                        d.objective(20),
                    ):
                        with self.assertRaises(RuntimeError):
                            await action
            save = self.root / "a" / "loader-state.json"
            self.assertEqual(json.loads(save.read_text()), held)
            async with (
                bench(self.root / "b", 7, cassette=True, resume=save) as desc,
                Instrument.connect(desc) as d,
            ):
                self.assertEqual(await loader_state(d), held)
                cur = held
                while cur["tick"] < STAGED:
                    cur = (await advance(d, "load", cur["tick"]))[0]
                self.assertEqual(cur["stage"], "gauge")
                self.assertGreater((await d.snap())[1].mean(), 1000)
            bad = self.root / "bad.json"
            bad.write_text(json.dumps(held | {"stage": "gauge"}))
            with self.assertRaisesRegex(ValueError, "inventory disagree"):
                async with bench(self.root / "c", 7, cassette=True, resume=bad):
                    pass

        asyncio.run(exercise())

    def test_cancel_job_preserves_intermediate_material(self):
        curtain = []

        def event(ev):
            if ev.get("loader", {}).get("gripper") == "gauge":
                curtain.append(ev)

        with self.assertRaises(JobCancelled):
            run_cassette_job(self.root, event, cancel=lambda: bool(curtain))
        saved = json.loads((self.root / "loader-state.json").read_text())
        self.assertEqual(saved["gauge_owner"], GRIP)
        self.assertFalse((self.root / "measurement.json").exists())

    @unittest.skipUnless(
        os.getenv("TRIACT_BLENDER"),
        "set TRIACT_BLENDER for the saved-geometry comparison",
    )
    def test_all_frames_match_saved_blender(self):
        script = self.root / "read.py"
        # F-curves evaluate the saved affine translations and the cubic comb, without a redraw.
        script.write_text("""import bpy,json,sys
from pathlib import Path
def channel(name,index):
    o=bpy.data.objects[name]
    return next(c for c in o.animation_data.action.fcurves if c.array_index==index and c.data_path=='location')
x=channel('Slide transfer X',0)
y=channel('Slide transfer Y',1)
j=channel('Slide jaw far',1)
r=channel('Slide retainer flexure',1)
g=channel('Cassette • retaining comb',2)
sx=channel('Specimen slide on stage',0)
sy=channel('Specimen slide on stage',1)
out={f:[x.evaluate(f),y.evaluate(f)-32,j.evaluate(f),r.evaluate(295)-r.evaluate(f),g.evaluate(f),sx.evaluate(f),sy.evaluate(f)] for f in range(1,313)}
Path(sys.argv[-1]).write_text(json.dumps(out))
""")
        dest = self.root / "actual.json"
        subprocess.run(
            [
                os.environ["TRIACT_BLENDER"],
                "-b",
                str(REVIEW / "TriAct.blend"),
                "--python-exit-code",
                "4",
                "--python",
                str(script),
                "--",
                str(dest),
            ],
            capture_output=True,
            check=True,
        )
        actual = json.loads(dest.read_text())
        self.assertEqual(len(actual), 312)
        for n, f in enumerate(ROUTE):
            s = pose(n)
            site = owner(n)
            xy = {GRIP: (s["x_mm"], s["y_mm"]), SLOT: (-80, -144), STAGE: (0, -32)}[
                site
            ]
            np.testing.assert_allclose(
                [
                    s[k]
                    for k in (
                        "x_mm",
                        "y_mm",
                        "jaw_open_mm",
                        "retainer_deflection_mm",
                        "comb_lift_mm",
                    )
                ]
                + list(xy),
                actual[str(f)],
                atol=0.001,
                err_msg=f"frame {f}, tick {n}",
            )
