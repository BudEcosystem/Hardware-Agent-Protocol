"""Synchronous bench-only owner transaction. No background heartbeat or motion retry."""

from dataclasses import dataclass
import re
import time
import zlib

MODES = {"off": 0, "xy": 1, "loader": 2, "seat": 3, "withdraw": 4}
PATTERN = re.compile(
    rb"DS1 BENCH ([0-9a-f]{16}) ([0-9a-f]{16}) ([0-9a-f]{16}) ([0-9a-f]{8}) ([0-9a-f]{3}) ([0-7]) ([0-9]+)"
)


@dataclass(frozen=True)
class Reading:
    uid: str
    boot: str
    challenge: str
    inputs: int
    commanded_outputs: int
    phase: int
    fault: int
    began: float


class Supervisor:
    """The owner must supply a short-timeout, exclusively held binary serial stream."""

    def __init__(self, port, enrolled_uid, enrolled_boot):
        if not all(
            re.fullmatch(r"[0-9a-f]{16}", t) for t in (enrolled_uid, enrolled_boot)
        ):
            raise ValueError("Pin the supervised board UID and current boot")
        self.port, self.uid, self.boot = port, enrolled_uid, enrolled_boot
        self.active = None

    def poll(self):
        began = time.monotonic()
        self.active = None
        self.port.write(b"DS1?\n")
        m = PATTERN.fullmatch(self.port.readline().strip())
        if not m or time.monotonic() - began >= 0.055:
            raise RuntimeError("Missing or late supervisor observation")
        uid, boot, nonce, inputs, outputs, phase, fault = [
            p.decode() for p in m.groups()
        ]
        if (uid, boot) != (self.uid, self.boot):
            raise RuntimeError("Supervisor identity or boot changed")
        self.active = Reading(
            uid,
            boot,
            nonce,
            int(inputs, 16),
            int(outputs, 16),
            int(phase),
            int(fault),
            began,
        )
        return self.active

    def submit(self, reading, mode, proofs):
        if reading is not self.active or self.active is None:
            raise RuntimeError("Obtain a new one-use reading")
        self.active = None
        if mode not in MODES or type(proofs) is not int or not 0 <= proofs <= 63:
            raise ValueError("Unknown command or predicate mask")
        if time.monotonic() - reading.began >= 0.050:
            raise RuntimeError("Supervisor evidence expired")
        body = f"DS1 {self.uid} {self.boot} {reading.challenge} {MODES[mode]} {proofs:02x}".encode()
        self.port.write(body + f" {zlib.crc32(body):08x}\n".encode())
        if self.port.readline().strip() != f"DS1 ACK {reading.challenge}".encode():
            raise RuntimeError("Request outcome unknown; observe before any new intent")
        return reading.challenge
