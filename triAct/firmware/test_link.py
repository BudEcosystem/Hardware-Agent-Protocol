"""Native firmware across an actual Linux PTY, including partial and damaged frames."""

import os
from pathlib import Path
import pty
import select
import subprocess
import time
import unittest

if __package__:
    from .link import Mode, Op, PodLink, Refused, Request, Status
else:
    from link import Mode, Op, PodLink, Refused, Request, Status

HERE = Path(__file__).parent


class SerialFirmware(unittest.TestCase):
    def setUp(self):
        master, slave = pty.openpty()
        self.link = PodLink(os.ttyname(slave))
        os.close(slave)
        self.addCleanup(self.link.close)
        self.emulator = subprocess.Popen(
            [os.environ.get("TRIACT_EMULATOR", HERE / "build/pod-emulator")],
            stdin=master,
            stdout=master,
        )
        os.close(master)
        self.addCleanup(self.end)

    def end(self):
        self.emulator.terminate()
        self.emulator.wait(timeout=2)

    def register(self):
        base = self.link.read()
        self.assertEqual(base.uid, "0123456789abcdef13579bdf")
        self.assertFalse(base.permit)
        r = self.link.exchange(Request(Op.CLAIM, base.boot, base.owner, 5321, 800))
        self.assertEqual(r.mode, Mode.CLAIMED)
        self.link.exchange(Request(Op.REFERENCE, r.boot, r.owner, 1, -50, 50, 1))
        return r.boot, r.owner

    def test_wire_recovery_and_exactly_one_move(self):
        boot, owner = self.register()
        frame = Request(Op.MOVE, boot, owner, 2, 25, 3).encode()
        damaged = bytearray(frame)
        damaged[16] ^= 3
        # A truncated packet immediately followed by a corrupt packet and line noise.
        os.write(self.link.fd, frame[:19] + damaged + b"TRTP\x02" + "noise".encode())
        self.assertFalse(select.select([self.link.fd], [], [], 0.03)[0])
        result = self.link.read()
        self.assertEqual(
            (result.mode, result.position, result.sequence), (Mode.READY, 0, 1)
        )
        intent = Request(Op.MOVE, boot, owner, 2, 25, 3)
        ack = self.link.exchange(intent)
        self.assertEqual(ack.move_sequence, 2)
        duplicate = self.link.exchange(intent)
        self.assertEqual(duplicate.status, Status.DUPLICATE)
        with self.assertRaises(Refused) as changed:
            self.link.exchange(Request(Op.MOVE, boot, owner, 2, -25, 3))
        self.assertEqual(changed.exception.reply.status, Status.SEQUENCE)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            state = self.link.read()
            if state.mode == Mode.HOLD:
                break
            time.sleep(0.01)
        self.assertEqual(
            (state.mode, state.position, state.encoder), (Mode.HOLD, 25, 6)
        )
        self.assertEqual(state.remaining, 0)
        self.link.stop()
        self.assertFalse(self.link.read().permit)
        self.assertEqual(self.link.exchange(intent).status, Status.DUPLICATE)
        self.assertFalse(self.link.read().permit)

    def test_encoder_bins_are_continuous_through_a_direction_reversal(self):
        boot, owner = self.register()
        for sequence, pulses, expected in ((2, 3, (3, 1)), (3, -6, (-3, -1))):
            self.link.exchange(Request(Op.MOVE, boot, owner, sequence, pulses, 2))
            deadline = time.monotonic() + 0.4
            while True:
                state = self.link.read()
                if state.mode == Mode.HOLD or time.monotonic() >= deadline:
                    break
                time.sleep(0.003)
            self.assertEqual(state.mode, Mode.HOLD)
            self.assertEqual((state.position, state.encoder), expected)

    def test_stop_mid_move_and_timeout(self):
        boot, owner = self.register()
        self.link.exchange(Request(Op.MOVE, boot, owner, 2, 50, 15))
        time.sleep(0.11)
        before = self.link.stop()
        self.assertGreater(before.position, 0)
        self.assertLess(before.position, 50)
        time.sleep(0.07)
        self.assertEqual(self.link.read().position, before.position)
        self.link.exchange(Request(Op.CLAIM, boot, owner, 978, 80))
        time.sleep(0.12)
        expired = self.link.read()
        self.assertEqual(expired.mode, Mode.TRIPPED)
        self.assertFalse(expired.permit)
        self.assertEqual(expired.fault, 3)
        with self.assertRaises(Refused):
            self.link.exchange(Request(Op.RENEW, boot, owner, 3, 1000))


if __name__ == "__main__":
    unittest.main()
