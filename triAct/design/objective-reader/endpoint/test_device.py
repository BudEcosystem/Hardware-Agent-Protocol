"""Run the physical main.py against pin/SPI doubles and a byte-stream pseudo-terminal."""

import contextlib
import io
import json
import os
from pathlib import Path
import pty
import runpy
import sys
import tty
import types
import unittest
from unittest.mock import patch

from observe import check

TEN = (0, 1, 0, 1, 1)
FORTY = (0, 0, 1, 1, 1)
OUT = (0, 0, 0, 0, 0)


def command(n):
    return ("OQ1 %016x\n" % n).encode()


class Done(Exception):
    pass


class HardwareLoop:
    """Each scene row takes effect at the first actual MCP3008 conversion of its burst."""

    def __init__(self, schedule, failed_current_bursts=()):
        self.schedule = schedule
        self.failed_current_bursts = failed_current_bursts
        self.burst = 0
        self.conversions = 0
        self.state = TEN
        self.pins = {}
        self.clock_us = 0
        self.read_counts = {}

    def run(self, stop_after):
        h = self

        class Pin:
            OUT = 1

            def __init__(self, number, *args, value=0):
                self.number = number
                h.pins[number] = value

            def value(self, value):
                h.pins[self.number] = value

        class SPI:
            def __init__(self, port, *, baudrate, polarity, phase, sck, mosi, miso):
                assert (
                    port,
                    baudrate,
                    polarity,
                    phase,
                    sck.number,
                    mosi.number,
                    miso.number,
                ) == (0, 100000, 0, 0, 18, 19, 16)

            def write_readinto(self, request, reply):
                if h.conversions % 84 == 0:
                    h.burst += 1
                    if h.burst > stop_after:
                        raise Done()
                    if h.burst in h.schedule:
                        h.state, data = h.schedule[h.burst]
                        if data:
                            assert os.write(master, data) == len(data)
                assert h.pins[17] == 0
                channel = (request[1] >> 4) & 7
                active = [i for i in range(5) if h.pins[2 + i]]
                assert len(active) <= 1
                if channel == 5:
                    value = (
                        52 if active and h.burst not in h.failed_current_bursts else 0
                    )
                else:
                    value = 90 if channel in active and h.state[channel] else 698
                reply[1], reply[2] = value >> 8, value & 255
                h.conversions += 1
                h.clock_us += 240

        class USB:
            def fileno(self):
                return slave

            def readinto(self, destination):
                assert len(destination) == 1, (
                    "A read beyond the one byte reported ready may block."
                )
                data = os.read(slave, 1)
                assert len(data) == 1
                destination[:] = data
                h.read_counts[h.burst] = h.read_counts.get(h.burst, 0) + 1
                return 1

            def readline(self):
                raise AssertionError(
                    "Polling one byte does not make a whole line ready."
                )

        tm = types.ModuleType("time")

        def sleep_us(n):
            h.clock_us += n

        tm.sleep_us = sleep_us
        tm.sleep_ms = lambda n: sleep_us(n * 1000)
        tm.ticks_ms = lambda: h.clock_us // 1000
        tm.ticks_diff = lambda a, b: a - b
        machine = types.SimpleNamespace(
            Pin=Pin, SPI=SPI, unique_id=lambda: b"\xe6\x61\x23\x45\x67\x89\xab\xcd"
        )
        master, slave = pty.openpty()
        output = io.StringIO()
        with contextlib.ExitStack() as st:
            st.callback(os.close, master)
            st.callback(os.close, slave)
            tty.setraw(slave)
            os.set_blocking(slave, False)
            st.enter_context(patch.dict(sys.modules, {"time": tm, "machine": machine}))
            st.enter_context(patch.object(sys, "stdin", USB()))
            st.enter_context(contextlib.redirect_stdout(output))
            try:
                runpy.run_path(
                    str(Path(__file__).with_name("main.py")), run_name="__main__"
                )
            except Done:
                pass
        return [json.loads(line) for line in output.getvalue().splitlines()]


class DeviceLoop(unittest.TestCase):
    def test_cold_release_then_stuck_depth(self):
        h = HardwareLoop(
            {
                1: (TEN, command(1)),
                5: (OUT, b""),
                6: (TEN, command(2)),
                10: (FORTY, command(3)),
            }
        )
        observed = h.run(13)
        self.assertEqual([r["objective"] for r in observed], [None, "10x", None])
        self.assertEqual([r["continuity_epoch"] for r in observed], [0, 0, 0])
        self.assertEqual([r["seat_epoch"] for r in observed], [0, 1, 1])
        self.assertIsNone(observed[0]["departure"])
        self.assertEqual([phase[i] for i, phase in enumerate(observed[0]["raw"][0][1:6])],
                         [698, 90, 698, 90, 90])
        self.assertEqual([r["seq"] for r in observed], [1, 2, 3])
        self.assertTrue(check(observed[1], "%016x" % 2, 0.2, "10x")[0])
        self.assertTrue(all(not h.pins[i] for i in range(2, 7)))

    def test_background_only_current_loss_persists_through_recovered_dry_seat(self):
        h = HardwareLoop(
            {1: (OUT, b""), 2: (TEN, command(1)), 6: (OUT, b""), 9: (TEN, command(2))},
            failed_current_bursts=(6, 7),
        )
        rows = h.run(12)
        self.assertEqual([r["objective"] for r in rows], ["10x", "10x"])
        self.assertEqual([r["continuity_epoch"] for r in rows], [0, 1])
        self.assertEqual([r["seat_epoch"] for r in rows], [1, 2])
        self.assertTrue(all(check(r, r["nonce"], 0.2, "10x")[0] for r in rows))

    def test_partial_and_oversized_command_preserve_same_lens_epoch(self):
        prefix = command(2)[:8]
        # A legitimate command stays partial for a complete departure + re-seat.
        # An oversized frame then floods multiple scan intervals, with an embedded
        # valid-looking suffix. A second same-barrel departure occurs during the flood.
        h = HardwareLoop(
            {
                1: (OUT, b""),
                2: (TEN, command(1)),
                6: (TEN, prefix),
                7: (OUT, b""),
                8: (TEN, b""),
                9: (TEN, command(2)[len(prefix) :]),
                13: (TEN, b"x" * 1024 + b"\xff" + command(3)[:-1]),
                15: (OUT, b""),
                16: (TEN, b""),
                32: (TEN, b"\n" + command(4)[:-1] + b"\r\n"),
                37: (TEN, command(4)),  # duplicate nonce still receives no second reply
            }
        )
        observed = h.run(40)
        self.assertEqual(
            [r["nonce"] for r in observed], ["%016x" % n for n in (1, 2, 4)]
        )
        self.assertEqual([r["seq"] for r in observed], [1, 2, 3])
        self.assertEqual([r["seat_epoch"] for r in observed], [1, 2, 3])
        self.assertTrue(all(check(r, r["nonce"], 0.2, "10x")[0] for r in observed))
        self.assertEqual(max(h.read_counts.values()), 64)
        self.assertGreater(sum(h.read_counts.values()), 1000)
        self.assertTrue(all(not h.pins[i] for i in range(2, 7)))


if __name__ == "__main__":
    unittest.main()
