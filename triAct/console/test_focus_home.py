"""Finite-motion integration of a stage plant, independent witnesses and released-rail receipts."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import secrets
import tempfile
import time
import unittest

from . import focus_home as home
from triAct.loader.endpoint import SENSOR


class Bench:
    def __init__(self, root, start=-2.45):
        ref = dict(
            scope_id="stand-a",
            mount_id="fork-a",
            uid="aa" * 8,
            boot="bb" * 8,
            calibration_id="f" * 64,
        )
        cfg = dict(
            qualification_id="survey-1",
            park_station_id="independent-band",
            axis="AX02",
            calibration_id=ref["calibration_id"],
            stage_sign=-1,
            encoder_sign=-1,
            coarse_pulses=25,
            fine_pulses=5,
            min_mm_per_pulse=0.00199,
            max_mm_per_pulse=0.00201,
            directional_slack_mm=0.004,
            stop_allowance_mm=0.00005,
            objective_axis_position=22,
        )
        self.conf = dict(focus_reference=ref, focus_home=cfg, ports=root / "ports.json")
        self.axes = {a: {} for a in ("AX01", "AX02", "AX03", "AX05", "AX09")}
        self.sp = {
            k: dict(
                axis=k,
                uid=f"{i:024x}",
                boot=12,
                encoder_evidence="simulated",
                reference_valid=True,
                absolute_pulses=22 if k == "AX05" else 100,
                encoder_edges=50,
                lower=-1400,
                upper=1600,
                max_move=200,
                motor_permit=False,
                vm_mv=0,
            )
            for i, k in enumerate(self.axes, 1)
        }
        self.reader_epoch = "reader-a"
        self.z = start
        self.start = start
        self.total_pulses = 0
        self.seq = 0
        self.lease = False
        self.active = 0
        self.pulsed = []
        self.stop_calls = []
        self.failure = None
        self.invalid_park = None
        self.stuck = None
        self.cancelled = False
        self.cancel = lambda: self.cancelled
        self.lost = False
        self.park_reads = 0
        self.lease_count = 0
        self.last_monitor = 0
        bits = sum(1 << SENSOR.index(k) for k in (*home.PARK_CONTACTS, "slot_glass", "stage_empty"))
        self.inv = dict(
            cassette_id="A",
            registration_id="B",
            controller_boot="C",
            custody_epoch=17,
            revision=4,
            slots=["slide", "", "", "", "", ""],
            stage="",
            sensors=bits,
            claim_ready=True,
            uncertain=False,
            phase=0,
            action=0,
        )

    @asynccontextmanager
    async def held_homing_leases(self):
        if self.lease:
            raise RuntimeError("Concurrent owner")
        self.lease = True
        self.lease_count += 1
        try:
            yield
        finally:
            self.lease = False

    def check_homing_leases(self):
        if not self.lease or self.lost:
            raise RuntimeError("Lease expired")

    async def focus_interlocks(self):
        h = {k: True for k in home.HARD}
        h.update(inputs=127, active=self.active)
        if self.active and self.failure == "limit_while_moving":
            h["lower_ok"] = False
            h["inputs"] &= ~8
        return h

    async def inventory(self):
        return dict(self.inv)

    async def axis_state(self, axis):
        return dict(self.sp[axis])

    async def observe_focus_park(self, nonce, axes):
        self.park_reads += 1
        ref = self.conf["focus_reference"]
        now = time.monotonic_ns()
        pid = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        p = dict(
            source="independent-station",
            station_id="independent-band",
            qualification_id=self.conf["focus_home"]["qualification_id"],
            scope_id=ref["scope_id"],
            mount_id=ref["mount_id"],
            challenge=nonce,
            host_boot_id=pid,
            issued_monotonic_ns=now,
            received_monotonic_ns=now,
            valid_until_monotonic_ns=now + 120_000_000,
            in_band=-3.72 <= self.z <= -2.21,
            lo_mm=-3.72,
            hi_mm=-2.21,
            axes=axes,
        )
        if self.invalid_park:
            p.update(self.invalid_park)
        if self.failure == "manual_at_park":
            self.sp["AX01"]["encoder_edges"] += 2
        return p

    async def observe_focus(self):
        self.seq += 1
        now = time.monotonic_ns()
        shadow = (
            max(0.0, min(1.0, 0.5 - (self.z + 3.0) / 0.5)) if self.stuck is None else self.stuck
        )
        r = dict(
            self.conf["focus_reference"],
            reader_epoch=self.reader_epoch,
            sequence=self.seq,
            challenge=secrets.token_hex(16),
            health="healthy",
            state="clear" if shadow <= 0.1 else "blocked" if shadow >= 0.9 else "edge",
            normalized_shadow=shadow,
            device_end_us=1000 * self.seq,
            received_monotonic_ns=now,
            valid_until_monotonic_ns=now + 120_000_000,
        )
        return dict(id=f"opt-{self.seq}", result=r)

    async def move(self, axis, *, pulses, key, home_check):
        assert self.lease and not self.active
        state = self.sp[axis]
        op = await self.observe_focus()
        if self.failure == "launch_drift":
            op["result"]["normalized_shadow"] = 1.0
        if home_check.require_park:
            op["result"]["park_state"] = (
                "outside" if self.failure == "park_lost_at_launch" else "inside"
            )
        home_check(dict(state), op)
        if self.failure == "refused":
            raise home.HomeRefused("Gateway refused before claim")
        self.active = int(axis[2:])
        self.pulsed.append((pulses, key))
        self.total_pulses += pulses
        before = state["encoder_edges"]
        raw = 50 - round(self.total_pulses * 17 / 75)
        if self.failure == "wrong_encoder":
            raw = before + 1 if pulses > 0 else before - 1
        state["encoder_edges"] = raw
        state["absolute_pulses"] += pulses
        self.z = round(self.start - self.total_pulses * 0.002, 6)
        if self.failure == "lost_reply":
            raise ConnectionError("Unknown terminal reply")
        if self.failure == "limit_while_moving":
            await asyncio.sleep(0.30)
        self.active = 0
        if self.failure == "manual_other":
            self.sp["AX01"]["encoder_edges"] += 1
        if self.failure == "changed_custody":
            self.inv["custody_epoch"] += 1
        if self.failure == "changed_shelf":
            self.inv["sensors"] |= 1 << SENSOR.index("index_1")
            self.inv["sensors"] ^= (1 << SENSOR.index("slot_empty")) | (
                1 << SENSOR.index("slot_glass")
            )
        r = dict(
            absolute_pulses=state["absolute_pulses"],
            encoder_edges=raw,
            delta_edges=-(raw - before),
            hub_port=axis,
            motor_permit=False,
            vm_off_mv=7,
        )
        if self.failure == "bad_release":
            r["vm_off_mv"] = 12000
        return dict(
            id="motor-" + key,
            pod_axis=axis,
            arguments={"pulses": pulses},
            result=r,
            focus_before=op,
        )

    async def stop_homing(self, axis):
        self.stop_calls.append(axis)
        self.active = 0


class FocusHoming(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    async def test_gated_autonomous_reference_and_same_key_never_drives_again(self):
        for i, start in enumerate((-3.70, -3.05, -2.24)):
            d = Bench(self.base / str(i), start)
            if i == 0:
                d.inv["claim_ready"] = False  # No loader transfer is requested by focus.
            if i == 1:  # Firmware retains the last completed transfer phase at idle.
                d.inv.update(phase=17, stage="dry-gauge")
                d.inv["sensors"] ^= (1 << SENSOR.index("stage_empty")) | (
                    1 << SENSOR.index("stage_glass")
                )
            events = []
            r = await home.home_focus(d, key="search", emit=events.append)
            self.assertEqual(r["status"], "referenced")
            self.assertFalse(d.lease)
            self.assertEqual(d.active, 0)
            self.assertLessEqual(abs(d.z + 3), 0.011)
            self.assertEqual(
                r["datum"]["spindles"]["AX02"]["absolute_pulses"], 100 + d.total_pulses
            )
            self.assertEqual(r["datum"]["spindles"]["AX01"]["absolute_pulses"], 100)
            self.assertEqual(r["datum"]["model_stage_offset_mm"], -3)
            self.assertEqual(len(r["steps"]), len(d.pulsed))
            self.assertEqual(len({k for _, k in d.pulsed}), len(d.pulsed))
            self.assertTrue(
                all(
                    s["receipt"]["vm_off_mv"] == 7
                    and s["pre_optical"]["sequence"] < s["post_optical"]["sequence"]
                    for s in r["steps"]
                )
            )
            self.assertEqual(sum(e["kind"] == "move" for e in events), len(d.pulsed))
            self.assertEqual(d.park_reads, 1)
            count = len(d.pulsed)
            with self.assertRaisesRegex(home.HomeFault, "already journaled"):
                await home.home_focus(d, key="search")
            self.assertEqual(count, len(d.pulsed))

    async def test_bad_park_station_nonce_range_and_snapshot_fenced_before_motion(self):
        root = self.base / "park"
        for patch in (
            {"source": "loader-stage-safe"},
            {"in_band": False},
            {"lo_mm": -4.1},
            {"hi_mm": -0.5},
            {"challenge": "00"},
            {"axes": {}},
            {"valid_until_monotonic_ns": 0},
        ):
            d = Bench(root)
            d.invalid_park = patch
            with self.subTest(patch=patch):
                with self.assertRaises(home.HomeFault):
                    await home.home_focus(d, key="one")
                self.assertFalse(d.pulsed)
        d = Bench(root)
        d.failure = "manual_at_park"
        with self.assertRaisesRegex(home.HomeFault, "Uncommanded"):
            await home.home_focus(d, key="two")
        d = Bench(root)
        d.inv["sensors"] &= ~(1 << SENSOR.index("stage_safe"))
        with self.assertRaisesRegex(home.HomeFault, "Loader"):
            await home.home_focus(d, key="three")
        for contact in ("jaw_grip", "clip_open", "slot_empty", "stage_glass"):
            d = Bench(root)
            d.inv["sensors"] |= 1 << SENSOR.index(contact)
            with self.subTest(contradictory=contact):
                with self.assertRaisesRegex(home.HomeFault, "Loader"):
                    await home.home_focus(d, key="contradictory-" + contact)
                self.assertFalse(d.pulsed)
        d = Bench(root)
        d.sp["AX05"]["absolute_pulses"] -= 5
        with self.assertRaisesRegex(home.HomeFault, "Objective"):
            await home.home_focus(d, key="four")

    async def test_unknown_outcome_is_journaled_stopped_and_requires_new_qualification(self):
        d = Bench(self.base)
        d.failure = "lost_reply"
        with self.assertRaises(home.HomeFault) as cm:
            await home.home_focus(d, key="lost")
        record = cm.exception.receipt
        self.assertEqual(record["status"], "indeterminate")
        self.assertTrue(record["recovery"]["rail_off_verified"])
        self.assertEqual(d.stop_calls, ["AX02"])
        self.assertFalse(d.lease)
        pending = next(self.base.rglob("pending.json"))
        self.assertEqual(json.loads(pending.read_text())["key"], "lost")
        d.failure = None
        with self.assertRaisesRegex(home.HomeFault, "independent recommissioning"):
            await home.home_focus(d, key="new")
        self.assertEqual(len(d.pulsed), 1)
        d.conf["focus_home"]["qualification_id"] = "independent-resurvey-2"
        r = await home.home_focus(d, key="requalified")
        self.assertEqual(r["prior_unresolved"]["key"], "lost")
        self.assertEqual(r["status"], "referenced")
        self.assertFalse(pending.exists())

    async def test_electrical_or_coordinate_disagreement_withdraws_and_leaves_no_datum(self):
        for case in (
            "wrong_encoder",
            "bad_release",
            "manual_other",
            "changed_custody",
            "changed_shelf",
            "limit_while_moving",
        ):
            with self.subTest(case=case):
                d = Bench(self.base / case)
                d.failure = case
                with self.assertRaises(home.HomeFault) as cm:
                    await home.home_focus(d, key="first")
                self.assertEqual(cm.exception.receipt["status"], "indeterminate")
                self.assertEqual(d.stop_calls, ["AX02"])
                self.assertFalse(d.lease)
                self.assertLessEqual(len(d.pulsed), 1)
                self.assertNotIn("datum", cm.exception.receipt)

    async def test_proven_refusal_and_launch_pose_check_do_not_issue_another_command(self):
        for case in ("refused", "launch_drift", "park_lost_at_launch"):
            d = Bench(self.base / case)
            d.failure = case
            with self.assertRaises(home.HomeFault) as cm:
                await home.home_focus(d, key="first")
            self.assertEqual(cm.exception.receipt["status"], "not_referenced")
            self.assertEqual(
                cm.exception.receipt["recovery"]["effect"], "refused_with_unchanged_readbacks"
            )
            self.assertFalse(d.pulsed)
            self.assertFalse(d.stop_calls)
            self.assertFalse(list((self.base / case).rglob("pending.json")))

    async def test_stuck_optical_path_stops_inside_physical_bound_and_cancellation_halts(self):
        for i, (start, value) in enumerate(((-3.70, 0.0), (-2.24, 1.0))):
            d = Bench(self.base / str(i), start)
            d.stuck = value
            with self.assertRaisesRegex(home.HomeFault, "travel budget") as cm:
                await home.home_focus(d, key="stuck")
            self.assertEqual(cm.exception.receipt["status"], "not_referenced")
            self.assertGreaterEqual(d.z, start - 1.60)
            self.assertLessEqual(d.z, start + 1.60)
            self.assertTrue(
                all(not s["receipt"]["motor_permit"] for s in cm.exception.receipt["steps"])
            )
        d = Bench(self.base / "cancel")

        def emit(e):
            if e["kind"] == "move":
                d.cancelled = True

        with self.assertRaisesRegex(home.HomeFault, "cancelled"):
            await home.home_focus(d, key="stopped", emit=emit)
        self.assertEqual(len(d.pulsed), 1)
        self.assertEqual(d.active, 0)

    def test_nonmeasurable_jog_or_mismatched_calibration_rejected(self):
        d = Bench(self.base)
        for patch in (
            {"fine_pulses": 4},
            {"stop_allowance_mm": 0.1},
            {"stage_sign": 0},
            {"max_mm_per_pulse": float("nan")},
            {"calibration_id": "other"},
        ):
            with self.assertRaises(ValueError):
                home.validate_home(d.conf["focus_home"] | patch, d.axes, d.conf["focus_reference"])


if __name__ == "__main__":
    unittest.main()
