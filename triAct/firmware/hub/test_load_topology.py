"""Independent shaft and electrical phase witnesses on a real native pod UART."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
import os
from pathlib import Path
import pty
import struct
import subprocess
import tempfile
import time
import unittest

from ..link import Mode, Op, PodLink, Request
from .load_fixture import DriveLoad, plant_snapshot

FIRMWARE = Path(__file__).resolve().parents[1]
LIGHT = DriveLoad(
    "Synthetic constant knob load for transmission tests",
    2,
    1,
    1,
    1,
    1,
    1,
    20,
    0,
    0,
    8,
    ((0, 1, 1),),
    upstream_backlash_pulses=5,
)


@contextmanager
def native_pod(load):
    with ExitStack() as stack:
        plant, rail = [stack.enter_context(tempfile.TemporaryFile()) for _ in range(2)]
        os.pwrite(rail.fileno(), bytes([5]), 0)
        fds = [plant.fileno(), rail.fileno()]
        args = [
            FIRMWARE / "build/pod-emulator",
            "--axis",
            "5",
            "--plant-fd",
            str(plant.fileno()),
            "--rail-fd",
            str(rail.fileno()),
        ]
        if load is not None:
            profile = stack.enter_context(tempfile.TemporaryFile())
            profile.write(load.encode())
            profile.seek(0)
            args.extend(["--load-fd", str(profile.fileno())])
            fds.append(profile.fileno())
        master, slave = pty.openpty()
        try:
            link = stack.enter_context(PodLink(os.ttyname(slave), timeout=1))
            child = subprocess.Popen(args, stdin=master, stdout=master, pass_fds=fds)
        finally:
            os.close(master)
            os.close(slave)
        try:
            yield link, plant, rail
        finally:
            child.terminate()
            child.wait(timeout=2)


def until(link, predicate):
    deadline = time.monotonic() + 2
    while True:
        reading = link.read()
        if predicate(reading):
            return reading
        if time.monotonic() >= deadline:
            raise AssertionError(f"Unmet pod state, last reply {reading!r}")
        time.sleep(0.002)


def claim(link, phase):
    base = until(link, lambda r: r.vm_mv == 12000)
    owner = link.exchange(
        Request(Op.CLAIM, base.boot, base.owner, 100 + base.owner, 1500)
    )
    return link.exchange(
        Request(Op.PHASE_REFERENCE, owner.boot, owner.owner, 1, -250, 250, phase + 1)
    )


def drive(link, reading, pulses):
    link.exchange(
        Request(
            Op.MOVE,
            reading.boot,
            reading.owner,
            reading.sequence + 1,
            pulses,
            LIGHT.period_ms,
        )
    )
    return until(link, lambda r: r.mode in (Mode.HOLD, Mode.TRIPPED))


class NativeDriveTopology(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(FIRMWARE), "all"], check=True)

    def test_held_reversals_and_repeated_power_cycles_preserve_the_loaded_flanks(self):
        # Independent endpoint construction: project the last driven coordinate
        # onto the interval allowed by the new input and both contacting flanks.
        def drag(previous, input_position, span):
            return max(
                input_position - (span + 1) // 2,
                min(previous, input_position + span // 2),
            )

        rotor = spindle = knob = emitted = upstream = downstream = 0
        cycles = [
            (8, -2),
            (-9,),
            (4, -1),
            (8,),
            (-5, -7),
            (3,),
            (11,),
            (-12,),
            (12, -3),
        ]
        with native_pod(LIGHT) as (link, plant, rail):
            for cycle, moves in enumerate(cycles, 1):
                start = claim(link, rotor % 32)
                for distance in moves:
                    start = drive(link, start, distance)
                    self.assertEqual((start.mode, start.fault), (Mode.HOLD, 0))
                    rotor += distance
                    next_spindle = drag(spindle, rotor, 5)
                    next_knob = drag(knob, next_spindle, 3)
                    upstream += abs(distance) - abs(next_spindle - spindle)
                    downstream += abs(next_spindle - spindle) - abs(next_knob - knob)
                    emitted += abs(distance)
                    spindle, knob = next_spindle, next_knob
                    self.assertEqual(start.encoder, round(spindle * 17 / 75))
                    self.assertEqual(start.phase_index, rotor % 32)
                    self.assertTrue(start.phase_known and start.bridge_enabled)
                    physical = plant_snapshot(plant)
                    self.assertEqual(physical["rotor_pulses"], rotor)
                    self.assertEqual(physical["upstream_backlash_steps"], upstream)
                    self.assertEqual(physical["downstream_backlash_steps"], downstream)
                    self.assertEqual(physical["engagements"], cycle)
                    self.assertEqual(physical["phase_alignment_steps"], 0)
                    self.assertEqual(physical["blocked_phase_alignments"], 0)
                    # The original optical fixture consumes this binary prefix.
                    self.assertEqual(
                        struct.unpack("<7q", os.pread(plant.fileno(), 56, 0)),
                        (knob, spindle, rotor, emitted, 0, 0, upstream + downstream),
                    )
                link.exchange(
                    Request(Op.RELEASE, start.boot, start.owner, start.sequence + 1)
                )
                os.pwrite(rail.fileno(), b"\x00", 0)
                off = until(link, lambda r: r.vm_mv == 0)
                self.assertFalse(off.permit or off.bridge_enabled)
                self.assertTrue(off.phase_known)
                self.assertEqual(plant_snapshot(plant), physical)
                os.pwrite(rail.fileno(), b"\x05", 0)
        self.assertGreater(upstream, 20)
        self.assertGreater(downstream, 10)

    def test_wrong_initial_phase_can_move_rotor_without_moving_knob(self):
        # Five unsolicited rotor increments take up three upstream and two
        # downstream; the first genuine three STEP pulses then drive the glass.
        load = replace(LIGHT, backlash_pulses=10, upstream_backlash_pulses=6)
        with native_pod(load) as (link, plant, _):
            end = drive(link, claim(link, 5), 3)
            self.assertEqual(
                (end.mode, end.encoder, end.phase_index), (Mode.HOLD, 1, 8)
            )
            physical = plant_snapshot(plant)
            self.assertEqual(
                (
                    physical["rotor_pulses"],
                    physical["spindle_pulses"],
                    physical["knob_pulses"],
                ),
                (8, 5, 3),
            )
            self.assertEqual(
                (
                    physical["emitted_steps"],
                    physical["phase_alignment_steps"],
                    physical["blocked_phase_alignments"],
                ),
                (3, 5, 0),
            )

    def test_locked_knob_blocks_initial_phase_alignment_and_subsequent_steps(self):
        locked = replace(
            LIGHT,
            backlash_pulses=0,
            upstream_backlash_pulses=0,
            load_knots=((0, 100, 100),),
        )
        with native_pod(locked) as (link, plant, _):
            end = drive(link, claim(link, 5), 25)
            self.assertEqual(
                (end.mode, end.fault, end.permit), (Mode.TRIPPED, 5, False)
            )
            physical = plant_snapshot(plant)
            self.assertEqual(
                (
                    physical["rotor_pulses"],
                    physical["spindle_pulses"],
                    physical["knob_pulses"],
                ),
                (0, 0, 0),
            )
            self.assertEqual(
                (
                    physical["phase_alignment_steps"],
                    physical["blocked_phase_alignments"],
                ),
                (0, 1),
            )
            self.assertEqual(physical["stalled_steps"], physical["emitted_steps"])
            self.assertEqual(end.phase_index, (5 + physical["emitted_steps"]) % 32)

    def test_new_command_while_holding_cannot_reset_a_stalled_rotor(self):
        one_way_load = replace(
            LIGHT,
            backlash_pulses=0,
            upstream_backlash_pulses=0,
            load_knots=((0, 100, 1),),
        )
        with native_pod(one_way_load) as (link, plant, _):
            end = drive(link, claim(link, 0), 1)
            self.assertEqual((end.mode, end.phase_index), (Mode.HOLD, 1))
            end = drive(link, end, -1)
            physical = plant_snapshot(plant)
            self.assertEqual((end.mode, end.phase_index), (Mode.HOLD, 0))
            self.assertEqual(
                (
                    physical["engagements"],
                    physical["stalled_steps"],
                    physical["rotor_pulses"],
                ),
                (1, 2, 0),
            )
            link.exchange(Request(Op.RELEASE, end.boot, end.owner, end.sequence + 1))
            end = drive(link, claim(link, 0), -4)
            physical = plant_snapshot(plant)
            self.assertEqual((end.mode, end.encoder), (Mode.HOLD, -1))
            self.assertEqual(
                (
                    physical["engagements"],
                    physical["phase_alignment_steps"],
                    physical["rotor_pulses"],
                    physical["knob_pulses"],
                ),
                (2, 0, -4, -4),
            )

    def test_slip_moves_rotor_and_observed_spindle_without_driving_the_knob(self):
        loose = replace(
            LIGHT,
            backlash_pulses=0,
            upstream_backlash_pulses=0,
            grip_at_spindle_mNm=0.1,
        )
        with native_pod(loose) as (link, plant, _):
            end = drive(link, claim(link, 0), 24)
            self.assertEqual((end.mode, end.encoder), (Mode.HOLD, 5))
            physical = plant_snapshot(plant)
            self.assertEqual(
                (
                    physical["rotor_pulses"],
                    physical["spindle_pulses"],
                    physical["slipped_steps"],
                    physical["knob_pulses"],
                ),
                (24, 24, 24, 0),
            )

    def test_optional_load_defaults_and_binary_legacy_prefix(self):
        legacy = DriveLoad(
            "Legacy single-gap profile", 2, 1, 1, 1, 1, 1, 20, 0, 0, 8, ((0, 1, 1),)
        )
        self.assertEqual(
            (legacy.upstream_backlash_pulses, legacy.downstream_backlash_pulses), (0, 8)
        )
        with self.assertRaises(ValueError):
            replace(legacy, upstream_backlash_pulses=9)
        with native_pod(None) as (link, plant, _):
            end = drive(link, claim(link, 0), -14)
            self.assertEqual(end.mode, Mode.HOLD)
            self.assertEqual(
                struct.unpack("<7q", os.pread(plant.fileno(), 56, 0)),
                (-14, -14, -14, 14, 0, 0, 0),
            )


if __name__ == "__main__":
    unittest.main()
