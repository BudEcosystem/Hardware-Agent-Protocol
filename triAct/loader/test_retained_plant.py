"""Raw TL1 to the compiled retained controller, with independent stock mechanics.

python -m triAct.loader.test_retained_plant --receipt /tmp/retained-stock.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import time
import tty
import unittest

from .client import DirectLoader, Op
from .stage_clip_plant import CREST_ANGLE, OPEN_ANGLE, OPEN_TRAVEL, profile
from .retained_plant import (
    Action,
    GATE_STROKE,
    STAGE_X,
    STAGE_Y,
    RACK_X,
    RACK_Y,
    RetainedPlant,
    PlantPump,
    shelf_height,
)

HERE = Path(__file__).resolve().parent
DONOR = HERE.parent / "design/rotor-reader/first-pickup"
OWNER = 0x37E541
RESULTS = []


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RawBench:
    """Isolate each initial configuration. Housekeeping persists through the VM cut."""

    def __init__(self, plant, *, before_step=None, retained_image=True):
        self.plant = plant
        self.tmp = tempfile.TemporaryDirectory()
        where = Path(self.tmp.name)
        sensors, outputs = where / "sensors", where / "outputs"
        self.pump = PlantPump(plant, sensors, outputs, before_step=before_step)
        self.pump.__enter__()
        self.up, up_tty = pty.openpty()
        self.aux, aux_tty = pty.openpty()
        try:
            tty.setraw(up_tty)
            tty.setraw(aux_tty)
            self.client = DirectLoader(os.ttyname(up_tty), timeout=0.45)
            image = "loader-retained-emulator" if retained_image else "loader-emulator"
            self.child = subprocess.Popen(
                [
                    HERE / "build" / image,
                    "--upstream",
                    "-",
                    "--aux",
                    os.ttyname(aux_tty),
                    "--sensors",
                    sensors,
                    "--actuators",
                    outputs,
                ],
                stdin=self.up,
                stdout=self.up,
                stderr=subprocess.PIPE,
            )
        finally:
            os.close(up_tty)
            os.close(aux_tty)
        self.state = self.read()
        self._renew_at = time.monotonic()

    def __enter__(self):
        return self

    def __exit__(self, typ, value, tb):
        self.child.terminate()
        self.child.wait(timeout=2)
        self.child.stderr.close()
        self.client.close()
        os.close(self.up)
        os.close(self.aux)
        try:
            self.pump.__exit__(typ, value, tb)
        finally:
            self.tmp.cleanup()

    def read(self):
        return self.client.command(Op.READ)

    def send(self, op, arg=0, *, seq=None):
        self.state = self.client.command(
            op,
            boot=self.state.boot,
            owner=OWNER,
            sequence=self.state.sequence + 1 if seq is None else seq,
            argument=arg,
        )
        return self.state

    def wait(self, predicate, timeout=4, expected_fault=0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.pump.error:
                raise RuntimeError("Physical plant failed") from self.pump.error
            self.state = self.read()
            if predicate(self.state):
                return self.state
            if self.state.fault and self.state.fault != expected_fault:
                raise AssertionError(
                    (self.state, self.pump.snapshot(), self.plant.history)
                )
            if self.state.owner and time.monotonic() - self._renew_at > 0.55:
                assert self.send(Op.RENEW, 2000).status == 0
                self._renew_at = time.monotonic()
            time.sleep(0.002)
        raise AssertionError(
            ("TL timeout", self.state, self.pump.snapshot(), self.plant.history)
        )

    def claim(self):
        self.plant.reconcile = False
        self.wait(lambda s: not (s.sensors & (1 << 25)))
        self.plant.reconcile = True
        self.wait(lambda s: s.claim_ready)
        assert self.send(Op.CLAIM, 2000, seq=1).status == 0
        self.plant.reconcile = False
        self._renew_at = time.monotonic()


def cut_phase(phase, direction):
    """Trigger solely from commanded actuator, actual position and stock geometry."""

    def when(p, a):
        if phase == "source-unlatched":
            # Fully docked, after source restraint opens, before FIRST X step.
            return (
                p.gripped is not None
                and p.jaw == 0
                and (
                    (
                        direction == "load"
                        and (p.x, p.y, p.gate) == (RACK_X, RACK_Y, GATE_STROKE)
                    )
                    or (
                        direction == "return"
                        and (p.x, p.y) == (STAGE_X, STAGE_Y)
                        and p.clip_open
                    )
                )
            )
        if phase == "under-tooth":
            travel = RACK_X - p.x
            return (
                a == (Action.X_CLEAR if direction == "load" else Action.X_SLOT)
                and p.y == RACK_Y
                and p.gripped is not None
                and 28 <= travel <= 34
            )
        if phase == "gate-changing":
            return 1.3 < p.gate < 2.5 and p.gripped is not None
        if phase == "jaw-closing":
            return a == Action.JAW_GRIP and 0.4 < p.jaw < 1.6
        if phase == "stage-crossing":
            return (
                p.y == STAGE_Y
                and p.gripped is not None
                and -33 <= p.x <= -28
                and a == (Action.X_STAGE if direction == "load" else Action.X_CLEAR)
            )
        if phase in ("before-crest", "after-crest"):
            # Select the opening stroke alone. Both sides of the energy barrier
            # have increased shoe travel immediately before the open flat.
            return (
                a == Action.CLIP_OPEN
                and p.gripped is not None
                and (
                    65 <= p.stage_cam.angle <= 75
                    if phase == "before-crest"
                    else 86 <= p.stage_cam.angle <= 94
                )
            )
        if phase == "stage-clip-changing":
            return 0.35 < p.clip < 1.05 and p.gripped is not None
        if phase == "lateral":
            return p.gripped is not None and RACK_Y + 25 < p.y < STAGE_Y - 25
        if phase == "jaw-releasing":
            return a == Action.JAW_OPEN and 0.4 < p.jaw < 1.6
        if phase == "index-between":
            return a == Action.INDEX and p.slot is None
        raise ValueError(phase)

    return when


def compact(p, shelf):
    shot = p.snapshot()
    g = shot["glass"][shelf - 1]
    return {
        "x_mm": p.x,
        "y_mm": p.y,
        "lift_mm": p.lift,
        "gate_mm": p.gate,
        "jaw_mm": p.jaw,
        "clip_mm": p.clip,
        "cam_deg": shot["cam_deg"],
        "jaw_bolt_depth_mm": shot["jaw_bolt_depth_mm"],
        "clip_open": p.clip_open,
        "clip_closed": p.clip_closed,
        "stock_uid": g["uid"],
        "stock_mm": g["xyz_mm"],
        "holders": g["holders"],
        "spans_gate": g["spans_gate"],
        "neighbor_count": len(shot["glass"]) - 1,
        "every_stock_held": all(x["holders"] for x in shot["glass"]),
        "incidents": shot["incidents"],
    }


class RetainedStockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(
            ["make", "-s", "-C", HERE, "native", "retained-native"], check=True
        )

    def test_all_shelves_roundtrip(self):
        for n in range(1, 7):
            with self.subTest(shelf=n):
                plant = RetainedPlant(initial_slot=1 + n % 6)
                with RawBench(plant) as rig:
                    rig.claim()
                    initial = {g.uid: (g.shelf, g.x, g.y) for g in plant.glass}
                    for op, direction in (
                        (Op.LOAD_STAGE, "load"),
                        (Op.RETURN_SLOT, "return"),
                    ):
                        start = len(plant.history)
                        self.assertEqual(rig.send(op, n).status, 0)
                        st = rig.wait(lambda s: s.landed and not s.mode)
                        self.assertFalse(st.fault)
                        with rig.pump.lock:
                            result = compact(plant, n)
                            history = plant.history[start:]
                            other = {
                                g.uid: (g.shelf, g.x, g.y)
                                for g in plant.glass
                                if g != plant.glass[n - 1]
                            }
                        self.assertEqual(result["incidents"], [])
                        self.assertTrue(result["every_stock_held"])
                        self.assertEqual(
                            other,
                            {
                                k: v
                                for k, v in initial.items()
                                if k != result["stock_uid"]
                            },
                        )
                        self.assertEqual(
                            result["holders"],
                            ["stage-clip" if direction == "load" else "rack-tooth"],
                        )
                        self.assertEqual(result["lift_mm"], shelf_height(n))
                        at_gate = [v for v in history if v["action"] == "GATE_OPEN"]
                        self.assertEqual(len(at_gate), 1)
                        if direction == "load":
                            self.assertEqual(at_gate[0]["gripped"], result["stock_uid"])
                        destination_open = [
                            v for v in history if v["action"] == "JAW_OPEN"
                        ][-1]
                        self.assertEqual(
                            destination_open["gate"],
                            GATE_STROKE if direction == "load" else 0,
                        )
                        for switch in (
                            v
                            for v in history
                            if v["action"] in ("GATE_CLOSE", "GATE_OPEN")
                        ):
                            self.assertEqual(
                                (switch["x"], switch["y"]), (RACK_X, RACK_Y)
                            )
                        self.assertEqual(rig.send(Op.RELEASE).status, 0)
                        self.assertTrue(rig.state.claim_ready)
                        RESULTS.append(
                            {
                                "case": "success",
                                "direction": direction,
                                "shelf": n,
                                "result": result,
                                "actuators": [
                                    v["action"]
                                    for v in history
                                    if v["action"] not in ("OFF", "HOLD")
                                ],
                            }
                        )
                        if direction == "load":
                            self.assertEqual(rig.send(Op.CLAIM, 2000, seq=1).status, 0)

    def interrupted(
        self,
        n,
        direction,
        phase,
        legacy=False,
        interrupted_gate="stuck",
        dock_detent=True,
        shock_mj=0.0,
    ):
        plant = RetainedPlant(
            initial_slot=1 + n % 6,
            stage_from_slot=n if direction == "return" else None,
            retained=not legacy,
            interrupted_gate=interrupted_gate,
            dock_detent=dock_detent,
        )
        trigger = cut_phase(phase, direction)
        cuts = []

        def interrupt(p, action, dt):
            if not cuts and trigger(p, action):
                cuts.append(compact(p, n))
                if p.stage_cam:
                    p.stage_cam.disturbance_to_close_mj = shock_mj
                p.power = False

        with RawBench(plant, before_step=interrupt, retained_image=not legacy) as rig:
            rig.claim()
            op = Op.LOAD_STAGE if direction == "load" else Op.RETURN_SLOT
            self.assertEqual(rig.send(op, n).status, 0)
            st = rig.wait(lambda s: bool(s.fault))
            self.assertTrue(cuts, st)
            self.assertEqual(
                (st.fault, st.owner, st.action, st.index_outputs), (2, 0, 0, 0)
            )
            self.assertFalse(st.landed or st.reconciled or st.claim_ready)
            if legacy:
                rig.wait(
                    lambda s: bool(s.sensors & (1 << 20)) and not s.glass_supply_ok,
                    expected_fault=2,
                )
            elif not dock_detent:
                rig.wait(lambda s: bool(s.sensors & (1 << 12)), expected_fault=2)
            elif interrupted_gate != "stuck":
                end_bit = 19 if interrupted_gate == "open" else 20
                rig.wait(lambda s: bool(s.sensors & (1 << end_bit)), expected_fault=2)
            if plant.stage_cam:
                # Let the unpowered physical cam settle; READ still runs on housekeeping.
                rig.wait(
                    lambda s: plant.stage_cam.angle == plant.stage_cam.cut_target,
                    expected_fault=2,
                )
            with rig.pump.lock:
                after = compact(plant, n)
            self.assertEqual(after["stock_mm"], cuts[0]["stock_mm"])
            if legacy:
                self.assertTrue(after["spans_gate"])
                self.assertIn(
                    after["stock_uid"] + ": returning tooth crosses sheet",
                    after["incidents"],
                )
            elif not dock_detent:
                self.assertEqual(after["holders"], [])
                self.assertIn(
                    after["stock_uid"] + ": no positive retention", after["incidents"]
                )
            else:
                self.assertTrue(after["every_stock_held"], after)
                self.assertEqual(after["incidents"], [])
            with rig.pump.lock:
                plant.power = True
            # Restoring voltage cannot resume the train, grant a fresh claim or
            # publish a landed glass. The reconciler key stays physically low.
            end = time.monotonic() + 0.035
            while time.monotonic() < end:
                st = rig.read()
                self.assertEqual((st.owner, st.action, st.index_outputs), (0, 0, 0))
                self.assertFalse(st.landed or st.claim_ready)
                time.sleep(0.003)
            self.assertNotEqual(rig.send(Op.CLAIM, 2000, seq=1).status, 0)
            RESULTS.append(
                {
                    "case": "legacy-cut"
                    if legacy
                    else ("cut" if dock_detent else "failed-dock-detent"),
                    "direction": direction,
                    "shelf": n,
                    "trigger": phase,
                    "gate_after_midstroke_cut": interrupted_gate,
                    "applied_cam_work_to_close_mJ": shock_mj,
                    "cam_preload_N": plant.stage_cam.preload_n
                    if plant.stage_cam
                    else None,
                    "before": cuts[0],
                    "after": after,
                    "TL_fault": st.fault,
                    "owner": st.owner,
                    "landed": st.landed,
                }
            )

    def test_clip_crest_and_cut_with_sheet_crossing_stage(self):
        for direction in ("load", "return"):
            for phase, angle in (("before-crest", 0), ("after-crest", OPEN_ANGLE)):
                self.interrupted(3, direction, phase)
                self.assertEqual(RESULTS[-1]["after"]["cam_deg"], angle)
            for work, end in ((0.0, OPEN_ANGLE), (0.05, OPEN_ANGLE), (0.15, 0.0)):
                self.interrupted(3, direction, "stage-crossing", shock_mj=work)
                run = RESULTS[-1]
                self.assertEqual(run["before"]["cam_deg"], OPEN_ANGLE)
                self.assertEqual(run["after"]["cam_deg"], end)
                self.assertEqual(run["after"]["holders"], ["jaw-travel-bolt"])

    def test_open_displacement_recurrence_and_stuck_follower_do_not_authorize(self):
        # Only the final 96° flat gives permission to transport. Find the earlier
        # crossing by bisecting the independently computed CAD support function.
        a, b = 0.0, CREST_ANGLE
        for _ in range(48):
            mid = (a + b) / 2
            if profile.support(mid) < profile.OPEN_HEIGHT:
                a = mid
            else:
                b = mid
        false_open = (a + b) / 2
        for fault in ("false-open", "stuck-shoe"):
            p = RetainedPlant(stage_from_slot=4)

            def inject(p, action, dt):
                if (
                    fault == "stuck-shoe"
                    and action == Action.CLIP_CLOSE
                    and 35 <= p.stage_cam.angle <= 54
                ):
                    p.stage_cam.shoe_stuck = True

            if fault == "false-open":
                p.stage_cam.jam_angle = false_open
            with RawBench(p, before_step=inject) as rig:
                rig.claim()
                self.assertEqual(rig.send(Op.RETURN_SLOT, 4).status, 0)
                state = rig.wait(lambda s: bool(s.fault), timeout=12)
                self.assertEqual((state.fault, state.owner, state.action), (5, 0, 0))
                self.assertFalse(state.landed or state.reconciled)
                self.assertFalse(state.sensors & ((1 << 17) | (1 << 18)))
                if fault == "false-open":
                    self.assertAlmostEqual(p.clip, OPEN_TRAVEL, places=6)
                else:
                    self.assertGreater(p.clip, 0.5)
                    self.assertLess(p.clip, OPEN_TRAVEL)
                self.assertEqual(
                    p.stage_cam.angle, false_open if fault == "false-open" else 0.0
                )
                if fault == "false-open":
                    self.assertEqual((p.x, p.y), (STAGE_X, STAGE_Y))
                else:
                    self.assertEqual((p.x, p.y), (-174.0, STAGE_Y))
                RESULTS.append(
                    dict(
                        case=fault,
                        angle=p.stage_cam.angle,
                        displacement=p.clip,
                        result=compact(p, 4),
                        TL_fault=state.fault,
                    )
                )

    def test_interrupted_crossings_on_all_shelves(self):
        for n in range(1, 7):
            for direction in ("load", "return"):
                with self.subTest(shelf=n, direction=direction):
                    self.interrupted(n, direction, "under-tooth")

    def test_interrupted_handoffs_and_index(self):
        for direction in ("load", "return"):
            for n, phase in enumerate(
                (
                    "index-between",
                    "jaw-closing",
                    "gate-changing",
                    "lateral",
                    "stage-clip-changing",
                    "jaw-releasing",
                ),
                1,
            ):
                with self.subTest(shelf=n, direction=direction, phase=phase):
                    self.interrupted(n, direction, phase)

    def test_source_seat_cut_with_and_without_passive_detent(self):
        for direction in ("load", "return"):
            for detent in (True, False):
                with self.subTest(direction=direction, detent=detent):
                    self.interrupted(
                        3, direction, "source-unlatched", dock_detent=detent
                    )

    def test_either_terminal_after_docked_midgate_cut(self):
        for end in ("closed", "open"):
            for direction in ("load", "return"):
                with self.subTest(end=end, direction=direction):
                    self.interrupted(
                        4, direction, "gate-changing", interrupted_gate=end
                    )

    def test_mechanical_interlocks_independent_of_firmware(self):
        plant = RetainedPlant()
        plant.advance(Action.GATE_OPEN, 4, 0, 0.002)
        self.assertEqual(plant.gate, 0)
        plant.x, plant.y = RACK_X, RACK_Y
        plant.advance(Action.GATE_OPEN, 4, 0, 0.002)
        self.assertTrue(0 < plant.gate < GATE_STROKE)
        plant.advance(Action.X_CLEAR, 4, 0, 0.002)
        self.assertEqual(plant.x, RACK_X)
        plant.gate, plant.jaw = 0.0, 1.0
        plant.advance(Action.X_CLEAR, 4, 0, 0.002)
        self.assertEqual(plant.x, RACK_X)
        plant.jaw = 0.0
        plant.advance(Action.X_CLEAR, 4, 0, 0.002)
        self.assertAlmostEqual(RACK_X - plant.x, 0.055)
        self.assertIn(
            "closed shutter key blocks departure with gripping jaw", plant.incidents
        )
        for withdraw, depth in (
            (0.1, 0),
            (1.45, 0),
            (2.05, 0.60),
            (2.95, 1.50),
            (12.0, 1.50),
        ):
            plant.x = RACK_X - withdraw
            self.assertAlmostEqual(plant.jaw_bolt_depth, depth)
        self.assertIn("undocked command cannot move the captive gate", plant.incidents)
        self.assertIn(
            "in-transition gate mechanically captures the carriage", plant.incidents
        )
        self.assertIn("nonterminal jaw commanded to leave dock", plant.incidents)

    def test_double_thickness_cannot_open_gate(self):
        plant = RetainedPlant()
        plant.glass[3].thickness = 2.0  # Stuck pair at the same pickup.
        with RawBench(plant) as rig:
            rig.claim()
            self.assertEqual(rig.send(Op.LOAD_STAGE, 4).status, 0)
            st = rig.wait(
                lambda s: bool(s.sensors & (1 << 13) and s.sensors & (1 << 14))
            )
            self.assertFalse(st.sensors & (1 << 23))
            self.assertEqual((st.action, plant.gate), (Action.JAW_GRIP, 0.0))
            st = rig.wait(lambda s: bool(s.fault), timeout=10.5)
            self.assertEqual((st.fault, st.action, st.owner), (5, 0, 0))
            self.assertFalse(st.landed or st.reconciled)
            self.assertEqual(plant.gate, 0.0)
            self.assertNotIn("GATE_OPEN", [h["action"] for h in plant.history])
            RESULTS.append(
                {
                    "case": "double-thickness",
                    "gauge_mm": 2.0,
                    "result": compact(plant, 4),
                    "TL_fault": st.fault,
                }
            )

    def test_noncommanded_sheet_loss_trips_native_output(self):
        displaced = []

        def slip(p, a, dt):
            if (
                not displaced
                and a == Action.Y_STAGE
                and p.gripped
                and p.y > RACK_Y + 30
                and p.y < STAGE_Y - 30
            ):
                # Stock leaves the edge pads. Keep displaced glass in world space.
                g = p.gripped
                displaced.append(g.uid)
                p.gripped = None
                g.x -= 2.0

        p = RetainedPlant()
        with RawBench(p, before_step=slip) as rig:
            rig.claim()
            self.assertEqual(rig.send(Op.LOAD_STAGE, 4).status, 0)
            st = rig.wait(lambda s: bool(s.fault))
            self.assertEqual(displaced, ["etched-04"])
            self.assertEqual((st.fault, st.action, st.owner), (4, 0, 0))
            self.assertFalse(st.landed or st.reconciled)
            self.assertFalse(st.sensors & (1 << 14))
            result = compact(p, 4)
            self.assertEqual(result["holders"], [])
            RESULTS.append(
                {"case": "lost-stock", "result": result, "TL_fault": st.fault}
            )

    def test_original_controller_and_unheld_spring_return(self):
        self.interrupted(4, "load", "under-tooth", legacy=True)
        sample = json.loads((DONOR / "review/gate-solids.json").read_text())["samples"][
            0
        ]
        self.assertEqual(sample["h"], 0)
        self.assertAlmostEqual(sample["stalled_glass_cut"][0][0], 0.900)
        RESULTS[-1]["archived_30_mm_withdrawal_closed_tooth_intersection_mm3"] = sample[
            "stalled_glass_cut"
        ][0][0]

    def test_output_does_not_prove_grip_or_presence(self):
        plant = RetainedPlant(initial_slot=1)
        plant.x, plant.y = RACK_X, RACK_Y
        plant.glass[0].x -= 1.0
        for _ in range(40):
            plant.advance(Action.JAW_GRIP, 1, 0, 0.001)
        self.assertEqual(plant.jaw, 0)
        self.assertTrue(plant.contacts() & 1 << 13)
        for bit in (14, 16, 23, 27):
            self.assertFalse(plant.contacts() & (1 << bit))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt", type=Path)
    args, rest = parser.parse_known_args()
    test = unittest.main(argv=[sys.argv[0], *rest], exit=False, verbosity=2)
    if not test.result.wasSuccessful():
        sys.exit(1)
    if args.receipt:
        args.receipt.parent.mkdir(exist_ok=True, parents=True)
        files = [
            HERE / x
            for x in (
                "retained_plant.py",
                "stage_clip_plant.py",
                "test_retained_plant.py",
                "loader.c",
                "loader.h",
                "native.c",
                "retained_sequence.h",
                "build/loader-retained-emulator",
                "build/loader-emulator",
            )
        ]
        files.extend(
            [
                DONOR / "review/gate-solids.json",
                DONOR / "parts.py",
                DONOR.parent / "passive-handoff/stage/cam_profile.py",
                DONOR.parent / "passive-handoff/gate/geometry.py",
                HERE.parent / "design/handling.py",
            ]
        )
        document = {
            "schema": "triact.retained-transfer-plant/2",
            "pass": True,
            "interface": "Correlated raw TL/TS over a PTY. Each command runs in the compiled native loader.",
            "model": "Six 75×25×1 mm rigid sheets, retained jaw endpoints, physical local keep-clear, "
            "position-derived glass, single and endpoint contacts. Ideal stationary travel after a cut. "
            "Simulated rates, ±0.05 mm single-stock gauge, exact in-plane registration, brake and "
            "available overcenter force against actual leaf load require a first article.",
            "limits": [
                "Full-depth key retracts the traveling jaw bolt. A separate overcenter spring must "
                "oppose pad forces and hold a terminal; both healthy and ineffective cases are tested.",
                "Open/closed gate held physically away from its cassette dock. Midstroke at the dock "
                "may stick or settle either way; no new custody credit follows a power loss.",
                "Stages are stopped at their sampled coordinates on loss. Coast, gravity, grip torque, "
                "glass edge force and stage-clip spring response under load require tests on hardware.",
                "The SC1 cam follows its CAD profile. Each unpowered cut assumes bounded disturbance work, constant 1 N preload and overdamped settling. Sensor match needs angle and actual shoe. Moving-axis coast, sensor tolerances and actual spring/friction remain unmeasured.",
            ],
            "sources": {str(f.relative_to(HERE.parent)): sha(f) for f in files},
            "runs": RESULTS,
        }
        args.receipt.write_text(json.dumps(document, indent=2) + "\n")
