"""TriAct's point-to-point pod wire protocol, version 1 (Linux serial)."""

from __future__ import annotations

from binascii import crc_hqx
from dataclasses import dataclass
from enum import IntEnum
import errno
import fcntl
import os
from pathlib import Path
import secrets
import select
import struct
import termios
from threading import Lock
import time
import tty

MANUAL_FAULT = 6  # POD_MANUAL in pod.h


class Op(IntEnum):
    READ = 1
    CLAIM = 2
    REFERENCE = 3
    MOVE = 4
    RENEW = 5
    STOP = 6
    CLEAR = 7
    RELEASE = 8
    PHASE_REFERENCE = 9
    PROBE_REFERENCE = 10
    RECOVER_MANUAL = 11


def probe_reference_code(phase_index: int, play_width: int, encoder_sign: int) -> int:
    """Pack the motor-side observation and unknown initial play width for one bounded train."""
    if (type(phase_index) is not int or not 0 <= phase_index < 32
            or type(play_width) is not int or not 0 <= play_width <= 64
            or type(encoder_sign) is not int or encoder_sign not in (-1, 1)):
        raise ValueError("Invalid recovery-probe phase, width or encoder polarity")
    return encoder_sign * (1 + phase_index + 32 * play_width)


class Mode(IntEnum):
    IDLE = 0
    CLAIMED = 1
    READY = 2
    WAKING = 3
    MOVING = 4
    SETTLING = 5
    HOLD = 6
    TRIPPED = 7


class Status(IntEnum):
    OK = 0
    DUPLICATE = 1
    BAD_ARGS = 2
    OLD_BOOT = 3
    OLD_OWNER = 4
    SEQUENCE = 5
    BUSY = 6
    NO_REFERENCE = 7
    TRIP = 8
    RANGE = 9
    BAD_OPCODE = 10


@dataclass(frozen=True)
class Request:
    op: Op
    boot: int = 0
    owner: int = 0
    sequence: int = 0
    a: int = 0
    b: int = 0
    c: int = 0

    def encode(self):
        body = struct.pack(
            "<2sBBIIIiiiH",
            b"TP",
            1,
            self.op,
            self.boot,
            self.owner,
            self.sequence,
            self.a,
            self.b,
            self.c,
            0,
        )
        return body + struct.pack("<H", crc_hqx(body, 0xFFFF))


@dataclass(frozen=True)
class Reply:
    op: Op
    echo: int
    status: Status
    mode: Mode
    fault: int
    permit: bool
    positive: bool
    driver_fault: bool
    boot: int
    owner: int
    sequence: int
    position: int
    encoder: int
    remaining: int
    move_sequence: int
    uid: str
    vm_mv: int
    lease_ms: int
    invalid_edges: int
    request_tag: int
    phase_index: int = 0
    phase_known: bool | None = None
    bridge_enabled: bool | None = None
    play_width: int | None = None
    play_flank: int | None = None
    modeled_spindle: int | None = None

    clutch_state: str | None = None
    clutch_epoch: int | None = None
    probe_spindle_lower: int | None = None
    probe_spindle_upper: int | None = None
    stage_recovery_revision: int | None = None
    probe_engage_ms: int | None = None

    @classmethod
    def decode(cls, frame):
        if len(frame) != 64 or frame[:3] != b"TR\x01":
            raise ValueError("Invalid pod response header")
        if crc_hqx(frame[:62], 0xFFFF) != int.from_bytes(frame[62:], "little"):
            raise ValueError("Damaged pod response")
        op, echo, status, mode, fault, flags = struct.unpack_from("<BIBBBB", frame, 3)
        fields = struct.unpack_from("<IIIiiiI", frame, 12)
        uid = "".join(f"{word:08x}" for word in struct.unpack_from("<III", frame, 40))
        vm, lease, invalid, tag = struct.unpack_from("<HHIH", frame, 52)
        play = (lease & 0xF000) in (0x9000, 0xB000, 0xD000, 0xF000)
        probe = op == Op.READ and lease & 0xF000 == 0x2000
        stage_cap = (op == Op.READ and status == Status.OK and
                     lease & 0xF000 == 0x3000 and fields[6] >> 8 == 0x535250)
        flank_known = play and (fields[6] & 0xFF) != 0xFF
        clutch = (
            op == Op.READ and lease & 0xF000 == 0x1000 and fields[6] >> 8 == 0x434C54
        )
        states = ("unsupported", "engaged", "released", "transition", "invalid")
        return cls(
            Op(op),
            echo,
            Status(status),
            Mode(mode),
            fault,
            bool(flags & 1),
            bool(flags & 2),
            bool(flags & 4),
            *fields,
            uid,
            vm,
            lease & 0x0FFF,
            invalid,
            tag,
            flags >> 3,
            False if probe else (bool(lease & 0x4000) if lease & 0x8000 else None),
            bool(lease & 0x2000) if lease & 0x8000 else None,
            fields[6] >> 8 if play else None,
            fields[6] & 0xFF if flank_known else None,
            fields[5] if flank_known else None,
            states[fields[6] & 0xFF]
            if clutch and fields[6] & 0xFF < len(states)
            else None,
            fields[5] if clutch else None,
            fields[5] if probe else None,
            struct.unpack_from("<i", frame, 36)[0] if probe else None,
            fields[6] & 0xFF if stage_cap else None,
            fields[5] if stage_cap else None,
        )


class Refused(RuntimeError):
    def __init__(self, reply):
        super().__init__(
            f"Pod refused {reply.op.name}: {reply.status.name} (mode {reply.mode.name}, fault {reply.fault})"
        )
        self.reply = reply


class SerialPort:
    """Exclusive, bounded 115200-8N1 transport for one named device."""

    def __init__(self, path: str | Path, *, timeout: float = 0.20):
        if not 0.01 <= timeout <= 2:
            raise ValueError("Timeout must be between 0.01 and 2 seconds")
        self.timeout = timeout
        self.lock = Lock()
        self.rx = bytearray()
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.previous = termios.tcgetattr(self.fd)
            tty.setraw(self.fd, when=termios.TCSANOW)
            config = termios.tcgetattr(self.fd)
            config[2] |= termios.CLOCAL | termios.CREAD
            config[2] &= ~getattr(termios, "CRTSCTS", 0)
            config[4] = config[5] = termios.B115200
            termios.tcsetattr(self.fd, termios.TCSANOW, config)
            termios.tcflush(self.fd, termios.TCIFLUSH)
        except BaseException:
            os.close(self.fd)
            raise

    def close(self):
        with self.lock:
            if self.fd >= 0:
                try:
                    termios.tcsetattr(self.fd, termios.TCSANOW, self.previous)
                except (termios.error, OSError) as exc:
                    if exc.args[0] not in (errno.EIO, errno.ENODEV, errno.ENXIO):
                        raise
                finally:
                    os.close(self.fd)
                    self.fd = -1

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def frame(self, encoded, magic, size, match):
        """Send once and return the first integrity-checked, correlated response."""
        with self.lock:
            if self.fd < 0:
                raise OSError("Port is closed")
            deadline = time.monotonic() + self.timeout
            sent = 0
            while sent < len(encoded):
                wait = max(0.0, deadline - time.monotonic())
                if not select.select([], [self.fd], [], wait)[1]:
                    raise TimeoutError("Pod transmission timed out")
                sent += os.write(self.fd, encoded[sent:])
            while time.monotonic() < deadline:
                while len(self.rx) >= size:
                    where = self.rx.find(magic)
                    if where < 0:
                        del self.rx[: -(len(magic) - 1)]
                        break
                    del self.rx[:where]
                    if len(self.rx) < size:
                        break
                    try:
                        response = match(self.rx[:size])
                    except ValueError:
                        del self.rx[:1]
                        continue
                    del self.rx[:size]
                    if response is not None:
                        return response
                wait = max(0.0, deadline - time.monotonic())
                if not select.select([self.fd], [], [], wait)[0]:
                    break
                data = os.read(self.fd, 256)
                if not data:
                    raise ConnectionError("Pod serial link closed")
                self.rx.extend(data)
        raise TimeoutError("No matching response before the serial deadline")


class PodLink(SerialPort):
    """Point-to-point pod port with half-duplex turnaround in the hardware adapter."""

    def read(self):
        return self.exchange(Request(Op.READ, sequence=secrets.randbits(32), a=80))

    def stop(self):
        return self.exchange(Request(Op.STOP, sequence=secrets.randbits(32)))

    def exchange(self, request):
        encoded = request.encode()

        def match(frame):
            reply = Reply.decode(frame)
            if (reply.op, reply.echo, reply.request_tag) != (
                request.op,
                request.sequence,
                int.from_bytes(encoded[-2:], "little"),
            ):
                return None
            if reply.status in (Status.OK, Status.DUPLICATE) and request.op not in (
                Op.READ,
                Op.STOP,
            ):
                expected = request.owner + int(request.op == Op.CLAIM)
                if reply.boot != request.boot or reply.owner != expected:
                    return None
            return reply

        reply = self.frame(encoded, b"TR\x01", 64, match)
        if reply.status not in (Status.OK, Status.DUPLICATE):
            raise Refused(reply)
        return reply
