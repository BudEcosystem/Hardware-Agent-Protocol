"""Correlated local slide-controller requests, directly or through hub port 9."""

from __future__ import annotations

from binascii import crc_hqx
from dataclasses import dataclass
from enum import IntEnum
import struct

from triAct.firmware.link import SerialPort
from triAct.firmware.hub.transport import Command


class Op(IntEnum):
    READ = 1
    STOP = 2
    CLAIM = 3
    RENEW = 4
    LOAD_STAGE = 5
    RETURN_SLOT = 6
    RELEASE = 7
    AUX_ENABLE = 8


@dataclass(frozen=True)
class State:
    status: int
    mode: int
    phase: int
    action: int
    boot: int
    owner: int
    sequence: int
    sensors: int
    command: int
    fault: int
    slot: int
    landed: bool
    reconciled: bool
    custody_epoch: int
    claim_ready: bool
    index_phase: int
    index_outputs: int
    aux_permit: bool
    aux_epoch: int
    aux_owner: int
    dock_revision: int = 0
    dock_state: int = 0
    pickup_revision: int = 0

    @property
    def split_supply(self):
        return bool(self.sensors & (1 << 30))

    @property
    def glass_supply_ok(self):
        return bool(self.sensors & 1)

    @property
    def condenser_supply_ok(self):
        return bool(self.sensors & (1 << 31)) if self.split_supply else self.glass_supply_ok

    @property
    def motor_supplies_off(self):
        return not (self.glass_supply_ok or self.condenser_supply_ok)

    @property
    def condenser_power_ready(self):
        return (bool(self.sensors & 2) and self.condenser_supply_ok
                and not (self.split_supply and self.glass_supply_ok))

    @property
    def glass_power_ready(self):
        return (bool(self.sensors & 2) and self.glass_supply_ok
                and not (self.split_supply and self.condenser_supply_ok))


def encode(op, boot=0, owner=0, sequence=0, argument=0):
    p = struct.pack("<2sBBQIII6x", b"TL", 1, op, boot, owner, sequence, argument)
    return p + struct.pack("<H", crc_hqx(p, 0xFFFF))


def decode(q, frame):
    if (
        len(frame) != 64
        or frame[:3] != b"TS\x01"
        or frame[3] != q[3]
        or frame[36:40] != q[16:20]
        or frame[60:62] != q[30:32]
        or crc_hqx(frame[:62], 0xFFFF) != int.from_bytes(frame[62:], "little")
    ):
        return None
    return State(
        *frame[4:8],
        *struct.unpack_from("<QIIII", frame, 8),
        *frame[32:34],
        bool(frame[34]),
        bool(frame[35]),
        int.from_bytes(frame[40:44], "little"),
        bool(frame[44]),
        frame[45],
        frame[46],
        bool(frame[47]),
        *struct.unpack_from("<II", frame, 48),
        frame[56], frame[57], frame[58],
    )


class DirectLoader:
    def __init__(self, path, timeout=0.2):
        self.serial = SerialPort(path, timeout=timeout)

    def command(self, op, **fields):
        q = encode(op, **fields)
        return self.serial.frame(q, b"TS\x01", 64, lambda frame: decode(q, frame))

    def close(self):
        self.serial.close()


class HubLoader:
    """A caller owns the EXT supply grant and its watchdog renewals."""

    def __init__(self, hub, generation):
        self.hub = hub
        self.generation = generation

    def command(self, op, **fields):
        q = encode(op, **fields)
        _, frame = self.hub.command(
            Command.FORWARD, 9, q, expected_generation=self.generation
        )
        state = decode(q, frame)
        if state is None:
            raise IOError("Uncorrelated slide-controller reply; outcome unknown")
        return state
