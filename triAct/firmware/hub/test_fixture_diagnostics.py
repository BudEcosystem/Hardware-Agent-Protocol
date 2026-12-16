"""Native hub diagnostics over its USB PTY and a controlled downstream pod PTY."""

from binascii import crc_hqx
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import pty
import re
import select
import struct
import subprocess
import tempfile
import time
import tty
import unittest

from ..link import Op, Request
from .transport import Command, Outcome


FIRMWARE = Path(__file__).resolve().parents[1]


def seal(data):
    return data + struct.pack("<H", crc_hqx(data, 0xFFFF))


def read_exact(fd, count, *, timeout=2):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while len(data) < count:
        if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
            raise TimeoutError(f"Expected {count} PTY bytes, received {len(data)}")
        chunk = os.read(fd, count - len(data))
        if not chunk:
            raise EOFError("Native fixture closed its PTY")
        data.extend(chunk)
    return bytes(data)


class NativeTransferDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(FIRMWARE), "all"], check=True)
        cls.request = Request(Op.CLAIM, boot=1, sequence=0x175F39A2, a=500).encode()
        cls.reply = subprocess.run(
            [FIRMWARE / "build/pod-emulator"],
            input=cls.request,
            capture_output=True,
            check=True,
            timeout=3,
        ).stdout
        if len(cls.reply) != 64 or cls.reply[8] or cls.reply[:4] != b"TR\x01\x02":
            raise AssertionError(
                "Native pod did not supply a valid successful control reply"
            )

    def start_hub(self, stack, diagnostics):
        def pair():
            master, slave = pty.openpty()
            stack.callback(os.close, master)
            stack.callback(os.close, slave)
            tty.setraw(slave)
            return master, slave

        upstream, usb = pair()
        ports = [pair() for _ in range(9)]
        contacts, rails, ext = [
            stack.enter_context(tempfile.TemporaryFile()) for _ in range(3)
        ]
        os.pwrite(contacts.fileno(), b"\x7f", 0)
        inherited = [
            contacts.fileno(),
            rails.fileno(),
            ext.fileno(),
            *(slave for _, slave in ports),
        ]
        # Port 2 remains a real PTY, opened read-only at the board end.
        # Its input may be flushed, but transmission fails before any byte is sent.
        read_only_port = os.open(os.ttyname(ports[1][1]), os.O_RDONLY | os.O_NOCTTY)
        stack.callback(os.close, read_only_port)
        inherited[4] = read_only_port
        proc = subprocess.Popen(
            [FIRMWARE / "build/hub-emulator", *map(str, inherited)],
            stdin=usb,
            stdout=usb,
            stderr=diagnostics,
            pass_fds=tuple(inherited),
        )
        stack.callback(proc.wait, 2)
        stack.callback(proc.terminate)

        # Acknowledge the genuine boot-time loader STOP so it cannot add
        # unrelated diagnostic traffic during the pod cases.
        stop = read_exact(ports[8][0], 32)
        self.assertEqual(stop[:3], b"TL\x01")
        ack = bytearray(62)
        ack[:3] = b"TS\x01"
        ack[3] = stop[3]
        ack[32] = 1  # loader fault field LF_STOP, with every motor/permit off
        ack[36:40] = stop[16:20]
        ack[60:62] = stop[30:32]
        os.write(ports[8][0], seal(ack))

        generation, sequence = 0, 0

        def send(op, port, payload=bytes(32)):
            outer = seal(
                struct.pack(
                    "<2sBBB3xQI32s",
                    b"TH",
                    1,
                    op,
                    port,
                    generation,
                    sequence + 1,
                    payload,
                )
            )
            self.assertEqual(os.write(upstream, outer), len(outer))
            return outer

        def receive(outer, outcome, *, timeout=2):
            nonlocal generation, sequence
            raw = read_exact(upstream, 102, timeout=timeout)
            self.assertEqual(seal(raw[:100]), raw)  # no stdout text before/inside reply
            self.assertEqual(raw[:5], b"TS\x01" + outer[3:5])
            self.assertEqual(raw[5], outcome)
            self.assertEqual(raw[16:20], outer[16:20])
            self.assertEqual(raw[30:32], outer[52:54])
            generation = struct.unpack_from("<Q", raw, 8)[0]
            sequence = struct.unpack_from("<I", raw, 96)[0]
            return raw

        return upstream, ports, rails, send, receive

    def test_full_stderr_pipe_does_not_block_hub(self):
        with ExitStack() as stack:
            reader, writer = os.pipe()
            stack.callback(os.close, reader)
            stack.callback(os.close, writer)
            capacity = fcntl.fcntl(writer, fcntl.F_GETPIPE_SZ)
            filler = b"F" * capacity
            os.set_blocking(writer, False)
            self.assertEqual(os.write(writer, filler), capacity)
            with self.assertRaises(BlockingIOError):
                os.write(writer, b"X")
            # Give the hub ordinary blocking stderr, as it would inherit from a
            # caller. Opening its own nonblocking handle must leave ours alone.
            os.set_blocking(writer, True)
            _, ports, rails, send, receive = self.start_hub(stack, writer)
            self.assertEqual(receive(send(Command.INFO, 0), Outcome.OK)[21], 0)
            self.assertEqual(receive(send(Command.TAKE, 1), Outcome.OK)[20], 1)
            outer = send(Command.FORWARD, 1, self.request)
            self.assertEqual(read_exact(ports[0][0], 32), self.request)
            failed = receive(outer, Outcome.NO_REPLY)
            self.assertEqual((failed[20], failed[32:96]), (0, bytes(64)))
            self.assertEqual(os.pread(rails.fileno(), 1, 0), b"\x00")
            started = time.monotonic()
            info = receive(send(Command.INFO, 0), Outcome.OK, timeout=0.5)
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertEqual(info[20], 0)
            self.assertTrue(os.get_blocking(writer))
            # The pipe is first read after the second USB transaction succeeded.
            self.assertEqual(os.read(reader, capacity), filler)
            self.assertFalse(select.select([reader], [], [], 0)[0])

    def test_usb_reply_downstream_single_transmission_and_private_diagnostic(self):
        with ExitStack() as stack:
            errors = stack.enter_context(tempfile.TemporaryFile())
            upstream, ports, rails, send, receive = self.start_hub(stack, errors)
            self.assertEqual(receive(send(Command.INFO, 0), Outcome.OK)[21], 0)
            self.assertEqual(receive(send(Command.TAKE, 2), Outcome.OK)[20], 2)
            tx_failed = receive(
                send(Command.FORWARD, 2, self.request), Outcome.NO_REPLY
            )
            self.assertEqual((tx_failed[20], tx_failed[32:96]), (0, bytes(64)))
            self.assertEqual(
                select.select([upstream, ports[1][0]], [], [], 0.085)[0], []
            )
            lines = [(2, "write", 0)]

            def corrupt(offset, *, fix_crc=True):
                bad = bytearray(self.reply)
                bad[offset] ^= 1
                return seal(bad[:62]) if fix_crc else bytes(bad)

            cases = [
                (b"", "timeout"),
                (self.reply[:7], "timeout"),
                (corrupt(62, fix_crc=False), "reply-crc"),
                (corrupt(0), "header"),
                (corrupt(3), "opcode"),
                (corrupt(4), "sequence"),
                (corrupt(60), "request-tag"),
                (self.reply, None),
            ]
            for answer, reason in cases:
                with self.subTest(received=len(answer), reason=reason):
                    self.assertEqual(receive(send(Command.TAKE, 1), Outcome.OK)[20], 1)
                    outer = send(Command.FORWARD, 1, self.request)
                    self.assertEqual(read_exact(ports[0][0], 32), self.request)
                    if answer:
                        self.assertEqual(os.write(ports[0][0], answer), len(answer))
                    result = receive(outer, Outcome.NO_REPLY if reason else Outcome.OK)
                    self.assertEqual(result[32:96], bytes(64) if reason else self.reply)
                    self.assertEqual(result[20], 0 if reason else 1)
                    self.assertEqual(
                        os.pread(rails.fileno(), 1, 0), bytes([result[20]])
                    )
                    # Reads exclude neither a buffered second transmission nor a
                    # retry inside the hub's original 65 ms transfer interval.
                    self.assertEqual(
                        select.select([upstream, ports[0][0]], [], [], 0.085)[0], []
                    )
                    if reason:
                        lines.append((1, reason, len(answer)))
                    report = (
                        os.pread(errors.fileno(), 4096, 0).decode("ascii").splitlines()
                    )
                    self.assertEqual(len(report), len(lines))
                    for line, (port, expected, nbytes) in zip(
                        report, lines, strict=True
                    ):
                        m = re.fullmatch(
                            rf"native-hub port={port} device=pod reason={expected} rx={nbytes}/64 elapsed_ms=(\d+)",
                            line,
                        )
                        self.assertIsNotNone(m, line)
                        if expected == "timeout":
                            self.assertGreaterEqual(int(m.group(1)), 65)


if __name__ == "__main__":
    unittest.main()
