"""BHMS-Compact transport: message and value codecs, layouts, and framing over a byte stream.

Implements spec/bhms/11-compact-binding.md for the gateway side (and for tests, harnesses and conformance checks that
play either side): every message of §11.2 in both directions, the value codec of §11.4 with the refusals of
BHMS-CMP-010, the ``compact`` layouts of a description (§4.8), the static layout rules BHMS-DEV-070/071, and
:class:`CompactLink`, which carries payloads in the ``HM`` frames of ``protocol/serial/frame.py`` (reused through the
:mod:`bhms.transport.hm_frame` (a byte-identical copy, checked by a test; never reimplemented)) over a serial port, a pty, or a local Unix socket (never a network link, BHMS-SEC-050).

This module is the one Python compact codec. The top level imports only the standard library so that firmware test
harnesses without the SDK's dependencies can load it by path (``sdk/c/tests/host/bhms_host.py`` does); the description
digest and the frame codec are imported on first use.

Example::

    link = CompactLink(await open_stream("/dev/ttyACM0", baud=115200))
    link.start()
    link.send(hello_req(nonce=1), session=0)
    reply = await link.receive(timeout=2.0)       # Incoming(frame, message=Hello(...), wire=b"~HM...~")

Thread-safety: one event loop; the codecs are pure functions.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import logging
import math
import os
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

# ----------------------------------------------------------------------------------------------- constants

CHANNEL = 1
CHANNEL_MULTIDROP = 2
NODE_BROADCAST = 0xFF
CONTROL, STATUS_KIND, TELEMETRY = 1, 2, 3
COMPACT_VERSION = 2  # 2: STOP and STOP_ACK carry a correlation token (BHMS-CMP-050)
COMPACT_VERSION_V3 = 3  # 3: multi-drop, HOLD on lease loss, READ challenge, u64/i64/bytes
STOP_TOKEN_NONE = 0  # the token of an endpoint-originated STOP_ACK (its stop input, or a stop begun before its last HELLO): never a gateway's stop
MAX_PAYLOAD = 192

HELLO_REQ, INVOKE, CANCEL, READ, STOP, QUERY, HOLD = 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07
HELLO, STATUS, RESULT, VALUE, STOP_ACK, HOLD_ACK, ERROR = 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0xFF

HELLO_NEW_SESSION = 0x01
HELLO_SESSION_TAG = 0x02
FLAG_FENCING, FLAG_PERSISTENT_EPOCH, FLAG_STOP_SUPPORTED = 0x01, 0x02, 0x04
V3_HOLD, V3_MULTIDROP, V3_READ_CHALLENGE, V3_EXT_TYPES = 0x01, 0x02, 0x04, 0x08
V3_HOLD_HANDLE = 0x20
V3_RUN_GUARD = 0x40
RUN_PERMIT, GUARDED_INVOKE, RUN_CHALLENGE, GUARD_TRIP = 0x08, 0x09, 0x87, 0x88
GUARD_EXPIRED = 0xFE
HOLD_UNCONFIRMED, HOLD_REPORTED = 0, 1
V3_SESSION_TAG = 0x10

ST_ACCEPTED, ST_RUNNING, ST_COMPLETED, ST_FAILED, ST_CANCELED, ST_REJECTED = 1, 2, 3, 4, 5, 6
TERMINAL_STATES = (ST_COMPLETED, ST_FAILED, ST_CANCELED, ST_REJECTED)
CANCEL_NONE, CANCEL_REQUESTED, CANCEL_ACK, CANCEL_REFUSED, CANCEL_CONFIRMED = 0, 1, 2, 3, 4
PROGRESS_UNKNOWN = 255
EVIDENCE_NONE, EVIDENCE_REPORTED, EVIDENCE_MEASURED = 0, 1, 2
Q_VALID, Q_STALE, Q_INVALID, Q_UNKNOWN = 0, 1, 2, 3
AGE_UNKNOWN = 0xFFFFFFFF
READ_FRESH = 0x01
READ_CHALLENGE = 0x02
VEV_CHALLENGE_BIT = 0x80
STOPACK_INITIATED, STOPACK_CONFIRMED, STOPACK_UNSUPPORTED = 0, 1, 2

ERROR_CODES = {1: "MALFORMED", 2: "UNKNOWN_ACTION", 3: "UNKNOWN_PROPERTY", 4: "OUT_OF_RANGE", 5: "FENCED",
               6: "LEASE_REQUIRED", 7: "BUSY", 8: "HANDLE_UNKNOWN", 9: "SESSION_MISMATCH", 10: "EXPIRED",
               11: "UNSUPPORTED", 12: "PRECONDITION", 13: "INHIBITED", 14: "HANDLE_CONFLICT", 15: "INTERNAL"}
ERR = {name: code for code, name in ERROR_CODES.items()}
(E_MALFORMED, E_UNKNOWN_ACTION, E_UNKNOWN_PROPERTY, E_OUT_OF_RANGE, E_FENCED, E_LEASE_REQUIRED, E_BUSY, E_HANDLE_UNKNOWN,
 E_SESSION_MISMATCH, E_EXPIRED, E_UNSUPPORTED, E_PRECONDITION, E_INHIBITED, E_HANDLE_CONFLICT, E_INTERNAL) = range(1, 16)

# ERROR codes that do not guarantee that an INVOKE did not start (spec 11.2).
NOT_A_PROOF = frozenset({E_HANDLE_UNKNOWN, E_SESSION_MISMATCH, E_HANDLE_CONFLICT})

QUALITY_NAMES = {Q_VALID: "valid", Q_STALE: "stale", Q_INVALID: "invalid", Q_UNKNOWN: "unknown"}
VALUE_EVIDENCE_NAMES = {0: "measured", 1: "reported", 2: "commanded", 3: "estimated", 4: "simulated"}


class CompactError(ValueError):
    """A payload that is not a valid BHMS-Compact message (BHMS-CMP-002), or a layout that cannot be used."""


class CompactValueError(ValueError):
    """A value the wire cannot carry exactly (BHMS-CMP-010). ``code`` is the BHMS error code to report
    (``INVALID_ARGUMENT`` or ``OUT_OF_RANGE``); nothing may be sent."""

    def __init__(self, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.code, self.field = code, field


# ----------------------------------------------------------------------------------------------- messages


@dataclass(frozen=True)
class HelloReq:
    nonce: int
    flags: int = 0
    version: int = COMPACT_VERSION

    @property
    def new_session(self) -> bool:
        return bool(self.flags & HELLO_NEW_SESSION)

    def encode(self) -> bytes:
        return struct.pack("<BBBI", HELLO_REQ, self.version, self.flags, self.nonce)


@dataclass(frozen=True)
class Hello:
    flags: int
    digest8: bytes
    epoch: int
    nonce: int
    last_handle: int
    ring: int
    max_active: int
    max_args: int
    version: int = COMPACT_VERSION
    node_id: int = 0
    v3_caps: int = 0

    @property
    def hold_handle(self) -> bool:
        required = V3_HOLD | V3_HOLD_HANDLE
        return self.version == COMPACT_VERSION_V3 and self.v3_caps & required == required

    @property
    def run_guard(self) -> bool:
        return self.tagged and self.fencing and self.hold_handle and bool(self.v3_caps & V3_RUN_GUARD)

    @property
    def tagged(self) -> bool:
        return self.version == COMPACT_VERSION_V3 and bool(self.v3_caps & V3_SESSION_TAG)

    @property
    def frame_session(self) -> int:
        """The negotiated HM session. Only the low half identifies the boot epoch."""
        return (self.nonce << 32 | self.epoch) if self.tagged else self.epoch

    @property
    def fencing(self) -> bool:
        return bool(self.flags & FLAG_FENCING)

    @property
    def persistent(self) -> bool:
        return bool(self.flags & FLAG_PERSISTENT_EPOCH)

    @property
    def stop_supported(self) -> bool:
        return bool(self.flags & FLAG_STOP_SUPPORTED)

    def encode(self) -> bytes:
        base = struct.pack("<BBB8sIIHBBB", HELLO, self.version, self.flags, self.digest8, self.epoch, self.nonce,
                           self.last_handle, self.ring, self.max_active, self.max_args)
        if self.version >= COMPACT_VERSION_V3:
            return base + struct.pack("<BB", self.node_id, self.v3_caps)
        return base


@dataclass(frozen=True)
class Invoke:
    handle: int
    action: int
    args: bytes = b""
    fence: int = 0
    ttl_ms: int = 0
    guarded: bool = False

    def encode(self) -> bytes:
        kind = GUARDED_INVOKE if self.guarded else INVOKE
        return struct.pack("<BHBIH", kind, self.handle, self.action, self.fence, self.ttl_ms) + self.args


@dataclass(frozen=True)
class _GuardRound:
    handle: int
    fence: int
    round: int
    duration_ms: int

    def __post_init__(self) -> None:
        for value, maximum in ((self.handle, 65535), (self.fence, 0xFFFFFFFF),
                               (self.round, 0xFFFFFFFF), (self.duration_ms, 65535)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise CompactError("run guard fields must be positive and fit the wire layout")

    def _encode(self, kind: int) -> bytes:
        return struct.pack("<BHIIH", kind, self.handle, self.fence, self.round, self.duration_ms)


@dataclass(frozen=True)
class RunChallenge(_GuardRound):
    def encode(self) -> bytes:
        return self._encode(RUN_CHALLENGE)


@dataclass(frozen=True)
class RunPermit(_GuardRound):
    def encode(self) -> bytes:
        return self._encode(RUN_PERMIT)


@dataclass(frozen=True)
class GuardTrip:
    handle: int
    fence: int
    status: int

    def __post_init__(self) -> None:
        if (not 1 <= self.handle <= 65535 or not 1 <= self.fence <= 0xFFFFFFFF
                or self.status not in (HOLD_UNCONFIRMED, HOLD_REPORTED)):
            raise CompactError("invalid guard trip")

    def encode(self) -> bytes:
        return struct.pack("<BHIB", GUARD_TRIP, self.handle, self.fence, self.status)


@dataclass(frozen=True)
class Cancel:
    handle: int

    def encode(self) -> bytes:
        return struct.pack("<BH", CANCEL, self.handle)


@dataclass(frozen=True)
class Read:
    request: int
    prop: int
    flags: int = 0
    challenge: int | None = None

    @property
    def fresh(self) -> bool:
        return bool(self.flags & READ_FRESH)

    def encode(self) -> bytes:
        if self.challenge is not None:
            return struct.pack("<BHBBI", READ, self.request, self.prop, self.flags | READ_CHALLENGE, self.challenge)
        return struct.pack("<BHBB", READ, self.request, self.prop, self.flags)


@dataclass(frozen=True)
class Hold:
    resource_mask: int
    fence: int
    handle: int | None = None

    def encode(self) -> bytes:
        if self.handle is not None:
            if self.resource_mask != 0 or not 0 < self.handle <= 0xFFFF:
                raise CompactError("scoped HOLD requires mask zero and a nonzero u16 handle")
            return struct.pack("<BBIH", HOLD, 0, self.fence, self.handle)
        return struct.pack("<BBI", HOLD, self.resource_mask, self.fence)


@dataclass(frozen=True)
class HoldAck:
    resource_mask: int
    status: int = HOLD_UNCONFIRMED
    handle: int | None = None

    def encode(self) -> bytes:
        if self.handle is not None:
            if not self.resource_mask or not 0 < self.handle <= 0xFFFF:
                raise CompactError("scoped HOLD_ACK requires a resource mask and a nonzero u16 handle")
            return struct.pack("<BBBH", HOLD_ACK, self.resource_mask, self.status, self.handle)
        return struct.pack("<BBB", HOLD_ACK, self.resource_mask, self.status)


@dataclass(frozen=True)
class Stop:
    reason: int = 0
    token: int = 1  # non-zero, chosen by the gateway; both STOP_ACKs of this STOP echo it

    def encode(self) -> bytes:
        return struct.pack("<BBB", STOP, self.reason, self.token)


@dataclass(frozen=True)
class Query:
    handle: int

    def encode(self) -> bytes:
        return struct.pack("<BH", QUERY, self.handle)


@dataclass(frozen=True)
class Status:
    handle: int
    state: int
    cancel: int = 0
    progress: int = PROGRESS_UNKNOWN

    def encode(self) -> bytes:
        return struct.pack("<BHBBB", STATUS, self.handle, self.state, self.cancel, self.progress)


@dataclass(frozen=True)
class Result:
    handle: int
    state: int
    evidence: int = 0
    fault: int = 0
    fields: bytes = b""

    def encode(self) -> bytes:
        return struct.pack("<BHBBB", RESULT, self.handle, self.state, self.evidence, self.fault) + self.fields


@dataclass(frozen=True)
class Value:
    request: int
    prop: int
    quality: int
    evidence: int
    sequence: int
    age_ms: int
    raw: bytes = b""

    def encode(self) -> bytes:
        return struct.pack("<BHBBBII", VALUE, self.request, self.prop, self.quality, self.evidence, self.sequence,
                           self.age_ms) + self.raw


@dataclass(frozen=True)
class StopAck:
    outcome: int
    evidence: int = 0
    canceled: int = 0
    token: int = 0  # the STOP's token, or 0 for a stop the endpoint started itself

    def encode(self) -> bytes:
        return struct.pack("<BBBBB", STOP_ACK, self.outcome, self.evidence, self.canceled, self.token)


@dataclass(frozen=True)
class Error:
    request_type: int
    ident: int
    code: int
    detail: int = 0

    @property
    def name(self) -> str:
        return ERROR_CODES.get(self.code, f"UNKNOWN_{self.code}")

    def encode(self) -> bytes:
        return struct.pack("<BBHBB", ERROR, self.request_type, self.ident, self.code, self.detail)


Message = (HelloReq | Hello | Invoke | Cancel | Read | Stop | Query | Hold | Status | Result | Value | StopAck
           | HoldAck | Error | RunChallenge | RunPermit | GuardTrip)

# (struct format after the type byte, exact length incl. type byte or minimum for variable messages, variable?)
_FIXED: dict[int, tuple[struct.Struct, int, bool]] = {
    HELLO_REQ: (struct.Struct("<BBI"), 7, False),
    HELLO: (struct.Struct("<BB8sIIHBBB"), 24, True),
    INVOKE: (struct.Struct("<HBIH"), 10, True),
    GUARDED_INVOKE: (struct.Struct("<HBIH"), 10, True),
    RUN_CHALLENGE: (struct.Struct("<HIIH"), 13, False),
    RUN_PERMIT: (struct.Struct("<HIIH"), 13, False),
    GUARD_TRIP: (struct.Struct("<HIB"), 8, False),
    CANCEL: (struct.Struct("<H"), 3, False),
    READ: (struct.Struct("<HBB"), 5, True),
    STOP: (struct.Struct("<BB"), 3, False),
    QUERY: (struct.Struct("<H"), 3, False),
    HOLD: (struct.Struct("<BI"), 6, False),
    STATUS: (struct.Struct("<HBBB"), 6, False),
    RESULT: (struct.Struct("<HBBB"), 6, True),
    VALUE: (struct.Struct("<HBBBII"), 14, True),
    STOP_ACK: (struct.Struct("<BBBB"), 5, False),
    HOLD_ACK: (struct.Struct("<BB"), 3, False),
    ERROR: (struct.Struct("<BHBB"), 6, False),
}


def decode(payload: bytes) -> Message:
    """The message in ``payload``; :class:`CompactError` when its type is unknown or its length is not exactly the one its
    layout defines (BHMS-CMP-002: fixed messages exactly, variable ones at least their fixed part)."""
    if not payload:
        raise CompactError("empty payload")
    kind = payload[0]
    layout = _FIXED.get(kind)
    if layout is None:
        raise CompactError(f"unknown message type 0x{kind:02x}")
    fmt, length, variable = layout
    if kind in (HOLD, HOLD_ACK) and len(payload) == length + 2:
        handle, = struct.unpack_from("<H", payload, length)
        if not handle or (kind == HOLD) != (payload[1] == 0):
            raise CompactError("invalid scoped HOLD handle or resource mask")
        return (Hold if kind == HOLD else HoldAck)(*fmt.unpack_from(payload, 1), handle=handle)
    if len(payload) < length or (not variable and len(payload) != length):
        raise CompactError(f"message 0x{kind:02x} has {len(payload)} bytes, its layout needs "
                           f"{'at least ' if variable else ''}{length}")
    fields = fmt.unpack_from(payload, 1)
    rest = bytes(payload[length:])
    if kind == HELLO_REQ:
        return HelloReq(nonce=fields[2], flags=fields[1], version=fields[0])
    if kind == HELLO:
        version, flags, digest8, epoch, nonce, last, ring, active, max_args = fields
        if len(payload) == 24 and version != COMPACT_VERSION_V3:
            return Hello(flags, digest8, epoch, nonce, last, ring, active, max_args, version)
        if len(payload) == 26 and version != COMPACT_VERSION:
            return Hello(flags, digest8, epoch, nonce, last, ring, active, max_args, version, rest[0], rest[1])
        raise CompactError(f"HELLO v{version} length {len(payload)} must be 24 (v2) or 26 (v3)")
    if kind == RUN_CHALLENGE:
        return RunChallenge(*fields)
    if kind == RUN_PERMIT:
        return RunPermit(*fields)
    if kind == GUARD_TRIP:
        return GuardTrip(*fields)
    if kind in (INVOKE, GUARDED_INVOKE):
        handle, action, fence, ttl = fields
        return Invoke(handle, action, rest, fence, ttl, guarded=kind == GUARDED_INVOKE)
    if kind == CANCEL:
        return Cancel(*fields)
    if kind == READ:
        req, prop, flags = fields
        if len(payload) == 5:
            return Read(req, prop, flags)
        if len(payload) == 9 and (flags & READ_CHALLENGE):
            return Read(req, prop, flags, struct.unpack_from("<I", payload, 5)[0])
        raise CompactError(f"READ length {len(payload)} invalid for flags 0x{flags:02x}")
    if kind == STOP:
        return Stop(*fields)
    if kind == QUERY:
        return Query(*fields)
    if kind == HOLD:
        return Hold(*fields)
    if kind == STATUS:
        return Status(*fields)
    if kind == RESULT:
        return Result(fields[0], fields[1], fields[2], fields[3], rest)
    if kind == VALUE:
        request, prop, quality, evidence, sequence, age_ms = fields
        return Value(request, prop, quality, evidence, sequence, age_ms, rest)
    if kind == STOP_ACK:
        return StopAck(*fields)
    if kind == HOLD_ACK:
        return HoldAck(*fields)
    return Error(*fields)


# Builders of payloads (what a harness or a test sends or expects); each is `Message(...).encode()`.


def hello_req(nonce: int, new_session: bool = False) -> bytes:
    return HelloReq(nonce, HELLO_NEW_SESSION if new_session else 0).encode()


def hello(flags: int, digest8: bytes, epoch: int, nonce: int, last_handle: int, ring: int, max_active: int,
          max_args: int) -> bytes:
    return Hello(flags, digest8, epoch, nonce, last_handle, ring, max_active, max_args).encode()


def invoke(handle: int, action: int, args: bytes = b"", fence: int = 0, ttl_ms: int = 0) -> bytes:
    return Invoke(handle, action, args, fence, ttl_ms).encode()


def cancel(handle: int) -> bytes:
    return Cancel(handle).encode()


def query(handle: int) -> bytes:
    return Query(handle).encode()


def read(request: int, prop: int, fresh: bool = False, *, challenge: int | None = None) -> bytes:
    return Read(request, prop, READ_FRESH if fresh else 0, challenge=challenge).encode()


def hold(resource_mask: int, fence: int, *, handle: int | None = None) -> bytes:
    return Hold(resource_mask, fence, handle).encode()


def hold_ack(resource_mask: int, status: int = 0, *, handle: int | None = None) -> bytes:
    return HoldAck(resource_mask, status, handle).encode()


def wrap_multidrop(node_id: int, payload: bytes) -> bytes:
    return bytes([node_id & 0xFF]) + payload


def unwrap_multidrop(payload: bytes) -> tuple[int, bytes]:
    if not payload:
        raise CompactError("empty multidrop payload")
    return payload[0], payload[1:]


def stop(reason: int = 0, token: int = 1) -> bytes:
    return Stop(reason, token).encode()


def status(handle: int, state: int, cancel_state: int, progress: int) -> bytes:
    return Status(handle, state, cancel_state, progress).encode()


def result(handle: int, state: int, evidence: int, fault: int, fields: bytes = b"") -> bytes:
    return Result(handle, state, evidence, fault, fields).encode()


def value(request: int, prop: int, quality: int, evidence: int, seq: int, age_ms: int, raw: bytes = b"") -> bytes:
    return Value(request, prop, quality, evidence, seq, age_ms, raw).encode()


def stop_ack(outcome: int, evidence: int, canceled: int, token: int = 0) -> bytes:
    return StopAck(outcome, evidence, canceled, token).encode()


def error(req_type: int, ident: int, code: int, detail: int = 0) -> bytes:
    return Error(req_type, ident, code, detail).encode()


# ----------------------------------------------------------------------------------------------- values (§11.4)

_TYPES: dict[str, tuple[str, int, int | float, int | float]] = {
    "u8": ("<B", 1, 0, 255), "i8": ("<b", 1, -128, 127), "u16": ("<H", 2, 0, 65535), "i16": ("<h", 2, -32768, 32767),
    "u32": ("<I", 4, 0, 2**32 - 1), "i32": ("<i", 4, -(2**31), 2**31 - 1),
    "u64": ("<Q", 8, 0, 2**64 - 1), "i64": ("<q", 8, -(2**63), 2**63 - 1),
    "f32": ("<f", 4, -math.inf, math.inf), "bool": ("<B", 1, 0, 1),
    "bytes": ("", 0, 0, 255)}
TYPE_NAMES = tuple(_TYPES)
INTEGER_TYPES = ("u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64")
EXT_INTEGER_TYPES = ("u64", "i64")


def encode_bytes_tlv(data: bytes) -> bytes:
    if len(data) > 255:
        raise CompactValueError("OUT_OF_RANGE", f"bytes field length {len(data)} > 255")
    return bytes([len(data)]) + data


def decode_bytes_tlv(data: bytes) -> tuple[bytes, int]:
    if not data or len(data) < 1 + data[0]:
        raise CompactError("truncated bytes TLV")
    n = data[0]
    return data[1:1 + n], 1 + n
_TOLERANCE = 1e-9  # BHMS-CMP-010 / DEV-071
_F32_TOLERANCE = 1e-6


def type_width(type_name: str) -> int:
    return _TYPES[type_name][1]


def type_range(type_name: str) -> tuple[int | float, int | float]:
    return _TYPES[type_name][2], _TYPES[type_name][3]


def encode_value(type_name: str, scale: float | None, value: Any, *, name: str | None = None) -> bytes:
    """The wire bytes of ``value`` for one field; refuses, never rounds, clamps or truncates (BHMS-CMP-010).

    ``INVALID_ARGUMENT``: a value that is not within 1e-9 (relative) of an integer after division by ``scale``, a
    non-number, a non-finite number, an ``f32`` whose binary32 conversion differs by more than 1e-6 x max(1, |value|).
    ``OUT_OF_RANGE``: an integer outside the field type's range.
    """
    fmt, _width, low, high = _TYPES[type_name]
    where = f"{name!r}: " if name else ""
    if type_name == "bytes":
        import base64 as _b64

        if isinstance(value, (bytes, bytearray)):
            raw_b = bytes(value)
        elif isinstance(value, str):
            try:
                raw_b = _b64.b64decode(value, validate=True)
            except Exception as exc:
                raise CompactValueError("INVALID_ARGUMENT", f"{where}bytes field must be base64 string: {exc}", name) from None
        elif isinstance(value, list) and all(isinstance(x, int) and 0 <= x <= 255 for x in value):
            raw_b = bytes(value)
        else:
            raise CompactValueError("INVALID_ARGUMENT", f"{where}bytes field needs base64 string or bytes, got {value!r}", name)
        return encode_bytes_tlv(raw_b)
    if type_name == "bool":
        if not isinstance(value, bool):
            raise CompactValueError("INVALID_ARGUMENT", f"{where}bool field needs true or false, got {value!r}", name)
        return struct.pack(fmt, 1 if value else 0)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise CompactValueError("INVALID_ARGUMENT", f"{where}{type_name} field needs a finite number, got {value!r}", name)
    if type_name == "f32":
        try:
            packed = struct.pack(fmt, value)
        except OverflowError:
            raise CompactValueError("OUT_OF_RANGE", f"{where}{value!r} is outside the f32 range", name) from None
        back = struct.unpack(fmt, packed)[0]
        if abs(back - value) > _F32_TOLERANCE * max(1.0, abs(value)):
            raise CompactValueError("INVALID_ARGUMENT", f"{where}{value!r} cannot be carried exactly as f32 (got {back!r})", name)
        return packed
    quotient = Decimal(repr(value)) / Decimal(repr(scale)) if scale is not None else Decimal(repr(value))
    nearest = quotient.to_integral_value()
    if abs(quotient - nearest) > Decimal(_TOLERANCE) * max(Decimal(1), abs(quotient)):
        raise CompactValueError("INVALID_ARGUMENT", f"{where}{value!r} is not a whole number of "
                                f"{scale if scale is not None else 1} (BHMS-CMP-010)", name)
    wire = int(nearest)
    if not low <= wire <= high:
        raise CompactValueError("OUT_OF_RANGE", f"{where}{value!r} is outside the {type_name} range "
                                f"{low}..{high} x {scale if scale is not None else 1}", name)
    return struct.pack(fmt, wire)


def decode_value(type_name: str, scale: float | None, data: bytes, *, name: str | None = None) -> Any:
    """The JSON value of one field's wire bytes (``wire x scale`` in exact decimal arithmetic, so 501 x 0.1 is 50.1)."""
    if type_name == "bytes":
        import base64 as _b64

        raw_b, consumed = decode_bytes_tlv(data)
        if consumed != len(data):
            raise CompactError(f"field {name or 'bytes'}: trailing bytes ({len(data)} != {consumed})")
        return _b64.b64encode(raw_b).decode("ascii")
    fmt, width, _low, _high = _TYPES[type_name]
    if len(data) != width:
        raise CompactError(f"field {name or type_name} needs {width} bytes, got {len(data)}")
    raw = struct.unpack(fmt, data)[0]
    if type_name == "bool":
        if raw > 1:
            raise CompactError(f"field {name or 'bool'}: bool byte {raw} is neither 0 nor 1")
        return bool(raw)
    if type_name == "f32":
        if not math.isfinite(raw):
            raise CompactError(f"field {name or 'f32'}: non-finite f32")
        return raw
    if scale is None:
        return raw
    scaled = Decimal(raw) * Decimal(repr(scale))
    if scaled == scaled.to_integral_value() and Decimal(repr(scale)) == Decimal(repr(scale)).to_integral_value():
        return int(scaled)
    return float(scaled)


@dataclass(frozen=True)
class Field:
    """One argument, result or property field of a layout."""

    name: str
    type: str
    scale: float | None = None

    @property
    def width(self) -> int:
        return _TYPES[self.type][1]


def encode_fields(fields: Sequence[Field], values: Mapping[str, Any]) -> bytes:
    """The layout's fields concatenated in order (INVOKE arguments)."""
    missing = [f.name for f in fields if f.name not in values]
    if missing:
        raise CompactValueError("INVALID_ARGUMENT", f"missing argument(s) {missing}", missing[0])
    return b"".join(encode_value(f.type, f.scale, values[f.name], name=f.name) for f in fields)


def decode_fields(fields: Sequence[Field], data: bytes) -> dict[str, Any]:
    """The values of a RESULT's fields (exact length, BHMS-CMP-002; supports variable-length ``bytes`` TLV)."""
    import base64 as _b64

    has_var = any(f.type == "bytes" for f in fields)
    if not has_var:
        expected = sum(f.width for f in fields)
        if len(data) != expected:
            raise CompactError(f"result fields need {expected} bytes, got {len(data)}")
    out: dict[str, Any] = {}
    offset = 0
    for f in fields:
        if f.type == "bytes":
            raw_b, consumed = decode_bytes_tlv(data[offset:])
            out[f.name] = _b64.b64encode(raw_b).decode("ascii")
            offset += consumed
        else:
            if offset + f.width > len(data):
                raise CompactError(f"result field {f.name!r} truncated")
            out[f.name] = decode_value(f.type, f.scale, data[offset:offset + f.width], name=f.name)
            offset += f.width
    if offset != len(data):
        raise CompactError(f"result fields had {len(data) - offset} trailing byte(s)")
    return out


def _number(value: Any) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


@dataclass(frozen=True)
class EffectCheck:
    """One comparison in application units, compiled before opening the line."""

    property: str
    argument: str | None
    equals: int | float | bool | None
    tolerance: int | float

    def matches(self, value: Any, arguments: Mapping[str, Any]) -> bool:
        target = arguments.get(self.argument) if self.argument is not None else self.equals
        if isinstance(target, bool):
            return value is target
        if not _number(target) or not _number(value):
            return False
        # Decimal steps are part of the sidecar contract. Do not lose a boundary to float subtraction.
        return abs(Decimal(str(value)) - Decimal(str(target))) <= Decimal(str(self.tolerance))


@dataclass(frozen=True)
class ActionLayout:
    index: int
    args: tuple[Field, ...]
    result: tuple[Field, ...]
    run_guard_ms: int | None = None
    checks: tuple[EffectCheck, ...] = ()


@dataclass(frozen=True)
class PropertyLayout:
    index: int
    type: str
    scale: float | None = None

    @property
    def field(self) -> Field:
        return Field("value", self.type, self.scale)


@dataclass(frozen=True)
class Layouts:
    """The compact layouts of one description, by action and property name (never derived from name order, BHMS-CMP-011)."""

    actions: dict[str, ActionLayout] = field(default_factory=dict)
    properties: dict[str, PropertyLayout] = field(default_factory=dict)


def _field(entry: Any, where: str) -> Field:
    if not isinstance(entry, dict) or entry.get("type") not in _TYPES or not isinstance(entry.get("name", "value"), str):
        raise CompactError(f"{where}: not a compact field {entry!r}")
    scale = entry.get("scale")
    if scale is not None and (isinstance(scale, bool) or not isinstance(scale, int | float) or not scale > 0
                              or entry["type"] in ("f32", "bool", "bytes")):
        raise CompactError(f"{where}: scale must be a positive number on an integer field, got {scale!r} on {entry['type']}")
    return Field(entry.get("name", "value"), entry["type"], scale)


def _run_guard(action: Mapping[str, Any], layout: Mapping[str, Any]) -> int | None:
    if "runGuardMs" not in layout:
        return None
    window = layout["runGuardMs"]
    if (type(window) is not int or not 100 <= window <= 60000 or action.get("requiresLease") is not True
            or action.get("onLeaseLoss") != "hold"):
        raise CompactError("runGuardMs requires 100..60000 ms, requiresLease true and onLeaseLoss hold")
    return window


def _checks(action: Mapping[str, Any], layout: Mapping[str, Any],
            properties: Mapping[str, Any]) -> tuple[EffectCheck, ...]:
    if "checks" not in layout:
        return ()
    checks = layout["checks"]
    names = action.get("verifiedBy")
    if (action.get("completionEvidence") != "measured" or action.get("effect") in (None, "none")
            or not isinstance(names, list) or not all(isinstance(n, str) for n in names)
            or not isinstance(checks, list) or not checks):
        raise CompactError("checks require a measured effect, verifiedBy and a nonempty list of comparisons")
    inputs = action.get("input", {}).get("properties", {})
    compiled: list[EffectCheck] = []
    for entry in checks:
        if (not isinstance(entry, dict) or entry.keys() - {"property", "argument", "equals", "tolerance"}
                or ("argument" in entry) == ("equals" in entry)):
            raise CompactError("each check needs a property and exactly one of argument or equals")
        prop = entry.get("property")
        source = properties.get(prop) if isinstance(prop, str) else None
        if (not source or source.get("evidence") != "measured" or source.get("readEffect") != "none"
                or not source.get("compact")):
            raise CompactError(f"check {prop!r} needs a passive measured Compact property")
        schema = source.get("schema", {})
        boolean = schema.get("type") == "boolean"
        if not boolean and (schema.get("type") not in ("number", "integer") or not schema.get("x-bhms-unit")):
            raise CompactError(f"check {prop!r} needs a boolean or numeric measurement with a unit")
        tolerance = entry.get("tolerance", 0)
        if not _number(tolerance) or tolerance < 0 or (boolean and "tolerance" in entry):
            raise CompactError(f"check {prop!r}: only numeric comparisons allow a finite nonnegative tolerance")
        arg, expected = entry.get("argument"), entry.get("equals")
        if "argument" in entry:
            member = inputs.get(arg) if isinstance(arg, str) else None
            if (not member or not any(f.get("name") == arg for f in layout["args"])
                    or (boolean and member.get("type") != "boolean")
                    or (not boolean and (member.get("type") not in ("number", "integer")
                                         or member.get("x-bhms-unit") != schema["x-bhms-unit"]))):
                raise CompactError(f"check {prop!r}: argument must exist and match measurement type and units")
        elif not (isinstance(expected, bool) if boolean else _number(expected)):
            raise CompactError(f"check {prop!r}: equals must match measurement type")
        compiled.append(EffectCheck(prop, arg, expected, tolerance))
    if len(set(names)) != len(names) or sorted(c.property for c in compiled) != sorted(names):
        raise CompactError("checks must cover every verifiedBy property exactly once")
    return tuple(compiled)


def layouts_from_description(description: Mapping[str, Any]) -> Layouts:
    """The layouts of ``description``; :class:`CompactError` when an action or property has none (a compact device serves
    only layouts it can translate) or the indices repeat."""
    actions: dict[str, ActionLayout] = {}
    for name, action in (description.get("actions") or {}).items():
        raw = action.get("compact")
        if not isinstance(raw, dict) or not isinstance(raw.get("index"), int):
            raise CompactError(f"action {name!r} has no compact layout")
        actions[name] = ActionLayout(raw["index"], tuple(_field(f, f"action {name!r} args") for f in raw.get("args", [])),
                                     tuple(_field(f, f"action {name!r} result") for f in raw.get("result", [])),
                                     _run_guard(action, raw), _checks(action, raw, description.get("properties") or {}))
    properties: dict[str, PropertyLayout] = {}
    for name, prop in (description.get("properties") or {}).items():
        raw = prop.get("compact")
        if not isinstance(raw, dict) or not isinstance(raw.get("index"), int):
            raise CompactError(f"property {name!r} has no compact layout")
        one = _field({"name": "value", **raw}, f"property {name!r}")
        properties[name] = PropertyLayout(raw["index"], one.type, one.scale)
    for label, indices in (("action", [a.index for a in actions.values()]), ("property", [p.index for p in properties.values()])):
        if len(indices) != len(set(indices)):
            raise CompactError(f"{label} indices must be unique: {sorted(indices)}")
        if any(not 0 <= i <= 255 for i in indices):
            raise CompactError(f"{label} indices must fit a byte: {sorted(indices)}")
    return Layouts(actions, properties)


def layout_problems(description: Mapping[str, Any]) -> list[tuple[str, str]]:
    """``(requirement id, problem)`` for every violation of BHMS-DEV-070/071 in one description (empty: valid)."""
    out: list[tuple[str, str]] = []
    device = description.get("deviceId")

    def mirror(label: str, schema: dict[str, Any], field_type: str, scale: float | None) -> None:
        low, high = type_range(field_type)
        if scale is None:
            if field_type in INTEGER_TYPES:
                if schema.get("type") != "integer" and schema.get("multipleOf") != 1:
                    out.append(("BHMS-DEV-071", f"{label}: an unscaled integer field needs type integer or multipleOf 1"))
                if "minimum" in schema and schema["minimum"] < low or "maximum" in schema and schema["maximum"] > high:
                    out.append(("BHMS-DEV-071", f"{label}: minimum/maximum must lie inside the {field_type} range"))
            elif field_type == "bool" and schema.get("type") != "boolean":
                out.append(("BHMS-DEV-071", f"{label}: a bool field mirrors type boolean"))
            elif field_type == "bytes" and schema.get("type") != "string":
                out.append(("BHMS-DEV-071", f"{label}: a bytes field mirrors a base64 string"))
            return
        if abs(schema.get("multipleOf", 0) - scale) > 1e-12 * max(1.0, scale):
            out.append(("BHMS-DEV-071", f"{label}: scale {scale} must be mirrored by multipleOf (is {schema.get('multipleOf')!r})"))
        if "minimum" not in schema or "maximum" not in schema or schema["minimum"] < low * scale - 1e-9 \
                or schema["maximum"] > high * scale + 1e-9:
            out.append(("BHMS-DEV-071", f"{label}: minimum/maximum must lie inside the {field_type} range times {scale}"))

    action_indices: list[int] = []
    for name, action in (description.get("actions") or {}).items():
        layout = action.get("compact")
        if not layout:
            continue
        try:
            _run_guard(action, layout)
            _checks(action, layout, description.get("properties") or {})
        except CompactError as exc:
            out.append(("BHMS-DEV-070", f"{device}.{name}: {exc}"))
        action_indices.append(layout["index"])
        schema = action.get("input") or {}
        members = set(schema.get("properties") or {})
        names = [f["name"] for f in layout["args"]]
        if sorted(names) != sorted(members):
            out.append(("BHMS-DEV-070", f"{device}.{name}: args {names} must map every input member {sorted(members)} exactly once"))
        for f in layout["args"]:
            member = (schema.get("properties") or {}).get(f["name"], {})
            if f["name"] in members and f["name"] not in (schema.get("required") or []) and "default" not in member:
                out.append(("BHMS-DEV-070", f"{device}.{name}.{f['name']}: a mapped member must be required or declare a default"))
            mirror(f"{device}.{name}.{f['name']}", member, f["type"], f.get("scale"))
        output = (action.get("output") or {}).get("properties") or {}
        for f in layout["result"]:
            if f["name"] not in output:
                out.append(("BHMS-DEV-070", f"{device}.{name}: result field {f['name']!r} names no output member"))
            else:
                mirror(f"{device}.{name} result {f['name']}", output[f["name"]], f["type"], f.get("scale"))
    property_indices = []
    for name, prop in (description.get("properties") or {}).items():
        layout = prop.get("compact")
        if layout:
            property_indices.append(layout["index"])
            mirror(f"{device}.{name}", prop.get("schema") or {}, layout["type"], layout.get("scale"))
    for label, indices in (("action", action_indices), ("property", property_indices)):
        if len(indices) != len(set(indices)):
            out.append(("BHMS-DEV-070", f"{device}: {label} indices must be unique: {sorted(indices)}"))
    return out


def description_digest(description: Mapping[str, Any]) -> str:
    """``sha256:<hex>`` of the JCS form of ``description`` without its ``digest`` member (BHMS-DEV-021)."""
    from bhms.protocol.canonical import digest

    return digest({k: v for k, v in description.items() if k != "digest"})


def digest8_of(description: Mapping[str, Any]) -> bytes:
    """The first 8 bytes of the description digest: what the endpoint reports in HELLO (§11.2)."""
    return bytes.fromhex(description_digest(description)[len("sha256:"):])[:8]


# ----------------------------------------------------------------------------------------------- byte streams


class LinkClosed(ConnectionError):
    """The byte stream ended (device unplugged, peer closed)."""


class ByteStream(Protocol):
    """What :class:`CompactLink` needs of a serial port, pty or socket."""

    async def read(self) -> bytes:
        """Next bytes, or ``b""`` at end of stream."""

    def write(self, data: bytes, *, urgent: bool = False) -> None:
        """Queue ``data`` for sending; never blocks. ``urgent`` (STOP) may use reserved queue headroom a full queue refuses
        ordinary writes."""

    async def close(self) -> None: ...


log = logging.getLogger("bhms.transport.compact")
MAX_PENDING_OUTPUT = 16 * 1024  # bytes queued for a non-draining serial line before further writes are refused
URGENT_HEADROOM = 1024  # more queue that only urgent writes (STOP) may use: the safety path is never the first thing refused


class FdStream:
    """A non-blocking file descriptor (tty, pty, pipe) driven by the event loop."""

    def __init__(self, fd: int) -> None:
        os.set_blocking(fd, False)
        self._fd = fd
        self._loop = asyncio.get_running_loop()
        self._inbox: asyncio.Queue[bytes] = asyncio.Queue()
        self._out = bytearray()
        self.dropped = 0  # writes refused because the line has not drained (a stalled tty must not grow memory without bound)
        self._writing = False
        self._closed = False
        self._loop.add_reader(fd, self._on_readable)

    def _on_readable(self) -> None:
        try:
            data = os.read(self._fd, 4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        self._inbox.put_nowait(data)
        if not data:
            self._loop.remove_reader(self._fd)

    async def read(self) -> bytes:
        if self._closed and self._inbox.empty():
            return b""
        data = await self._inbox.get()
        if not data:
            self._inbox.put_nowait(b"")  # end of stream stays visible to every later read
        return data

    def write(self, data: bytes, *, urgent: bool = False) -> None:
        if self._closed:
            return
        if urgent:
            # Preempt any queued whole frames in `_out`: keep at most the currently mid-transmission HDLC frame
            # (up to the first closing 0x7e flag) so STOP hits the wire immediately instead of queuing behind 16 KiB.
            boundary = self._out.find(0x7E, 1)
            if boundary != -1:
                del self._out[boundary + 1 :]
        limit = MAX_PENDING_OUTPUT + (URGENT_HEADROOM if urgent else 0)
        if len(self._out) + len(data) > limit:
            self.dropped += 1  # whole writes only: a half frame would only cost the receiver a resynchronisation
            if urgent or self.dropped == 1 or self.dropped % 100 == 0:
                log.warning("compact link: the serial line is not draining (%d bytes queued); %d write(s) dropped%s",
                            len(self._out), self.dropped, " (INCLUDING A STOP)" if urgent else "")
            return
        self._out += data
        self._flush()

    def _flush(self) -> None:
        while self._out:
            try:
                written = os.write(self._fd, self._out)
            except BlockingIOError:
                if not self._writing:
                    self._loop.add_writer(self._fd, self._flush)
                    self._writing = True
                return
            except OSError:
                self._out.clear()
                break
            del self._out[:written]
        if self._writing:
            self._loop.remove_writer(self._fd)
            self._writing = False

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            self._loop.remove_reader(self._fd)
        if self._writing:
            with contextlib.suppress(Exception):
                self._loop.remove_writer(self._fd)
        with contextlib.suppress(OSError):
            os.close(self._fd)
        self._inbox.put_nowait(b"")


class SocketStream:
    """An asyncio ``StreamReader``/``StreamWriter`` pair (a local Unix socket)."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader, self._writer = reader, writer

    async def read(self) -> bytes:
        try:
            return await self._reader.read(4096)
        except (ConnectionError, OSError):
            return b""

    def write(self, data: bytes, *, urgent: bool = False) -> None:
        if not self._writer.is_closing():
            self._writer.write(data)

    async def close(self) -> None:
        self._writer.close()
        with contextlib.suppress(Exception):
            await self._writer.wait_closed()


def _open_serial_fd(path: str, baud: int, *, verify: Callable[[int], None] | None = None) -> int:
    import fcntl
    import termios
    import tty

    flags = os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK
    if verify is not None:
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        if verify is not None:
            verify(fd)
        if os.isatty(fd):
            # Cooperating bridges must never reconfigure, flush or drive an occupied line.
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            speed = getattr(termios, f"B{baud}", None)
            if speed is None:
                raise OSError(f"unsupported baud rate {baud}")
            tty.setraw(fd, termios.TCSANOW)
            attrs = termios.tcgetattr(fd)
            attrs[2] |= termios.CLOCAL | termios.CREAD
            attrs[4] = attrs[5] = speed
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            termios.tcflush(fd, termios.TCIOFLUSH)
    except termios.error as exc:
        # Linux can hang up between open and tcsetattr. The bridge retries OSError.
        os.close(fd)
        raise OSError(*exc.args) from exc
    except BaseException:
        os.close(fd)
        raise
    return fd


NETWORKED_SCHEMES = ("tcp:", "udp:", "ws:", "wss:", "http:", "https:", "tls:", "ssh:")


def refuse_networked(port: str) -> None:
    """Raise ``ValueError`` for a compact link that is not an exclusively owned local line (BHMS-SEC-050): the FCS-16 detects
    corruption, not forgery, so a networked or shared link would let any host on it command the endpoint. No scheme here offers
    an authenticated, encrypted channel, so every networked scheme is refused rather than offered in plaintext."""
    if port.lower().startswith(NETWORKED_SCHEMES) or "://" in port:
        raise ValueError(f"compact link {port!r} is networked: a gateway must not bridge a compact link without an authenticated, "
                         "encrypted channel (BHMS-SEC-050); use the exclusively owned serial line (/dev/ttyACM0, pty:<path>) "
                         "or a local unix:<path> socket")


class SpawnStream:
    """A locally spawned compact endpoint process connected over a POSIX PTY."""

    def __init__(self, master_fd: int, proc: asyncio.subprocess.Process) -> None:
        self._stream = FdStream(master_fd)
        self._proc = proc

    @property
    def dropped(self) -> int:
        return self._stream.dropped

    async def read(self) -> bytes:
        return await self._stream.read()

    def write(self, data: bytes, *, urgent: bool = False) -> None:
        self._stream.write(data, urgent=urgent)

    async def close(self) -> None:
        await self._stream.close()
        if self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 1.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self._proc.kill()
                with contextlib.suppress(Exception):
                    await self._proc.wait()


async def _open_spawn_stream(command: str) -> SpawnStream:
    import pty
    import shlex
    import subprocess
    import termios
    import tty

    argv = shlex.split(command)
    if not argv:
        raise ValueError("spawn: requires a command line")
    master_fd, slave_fd = pty.openpty()
    try:
        tty.setraw(slave_fd, termios.TCSANOW)
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=slave_fd, stdout=slave_fd, stderr=subprocess.DEVNULL, close_fds=True)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(master_fd)
        raise
    finally:
        with contextlib.suppress(OSError):
            os.close(slave_fd)
    return SpawnStream(master_fd, proc)


async def open_stream(port: str, baud: int = 115200, *, ssl: Any | None = None) -> ByteStream:
    """Open the physical link: ``/dev/ttyACM0`` (also ``serial:`` and ``pty:`` followed by a device path; configured with
    ``baud``, 8N1, raw), ``unix:/path/to/socket``, ``spawn:<command>``, or authenticated ``tcps://host:port`` when
    an ``SSLContext`` is explicitly provided (v0.4). Plaintext networked links remain refused (BHMS-SEC-050)."""
    if port.lower().startswith("tcps://") and ssl is not None:
        rest = port[len("tcps://"):]
        host, sep, port_s = rest.rpartition(":")
        if not sep or not port_s.isdigit():
            raise ValueError(f"bad tcps compact url {port!r}; expected tcps://host:port")
        reader, writer = await asyncio.open_connection(host.strip("[]"), int(port_s), ssl=ssl)
        return SocketStream(reader, writer)
    refuse_networked(port)
    if port.startswith("spawn:"):
        return await _open_spawn_stream(port[len("spawn:"):])
    if port.startswith("unix:"):
        path = port[5:]
        reader, writer = await asyncio.open_unix_connection(path[2:] if path.startswith("//") else path)
        return SocketStream(reader, writer)
    for prefix in ("serial:", "pty:"):
        if port.startswith(prefix):
            port = port[len(prefix):]
    if not port.startswith(("/", ".")):
        raise OSError(f"cannot open {port!r}: expected a device path, pty:<path>, unix:<path> or spawn:<command>")
    return FdStream(_open_serial_fd(port, baud))


# ----------------------------------------------------------------------------------------------- the link


@dataclass(frozen=True)
class Incoming:
    """One valid compact frame received: its header, decoded message and the exact wire bytes (both flags)."""

    frame: Any
    message: Message
    wire: bytes

    @property
    def session(self) -> int:
        return int(self.frame.session)

    @property
    def kind(self) -> int:
        return int(self.frame.kind)


def _frame_module() -> Any:
    from bhms.transport import hm_frame

    return hm_frame


class CompactLink:
    """Frames and unframes compact payloads over a :class:`ByteStream` (``role="endpoint"`` plays the MCU: it receives
    control frames and gateway messages, for scripted test endpoints).

    ``send`` encodes with ``protocol/serial/frame.py`` and writes at once (it never waits, so a STOP is on the wire before
    anything queued behind it could be). Received bytes go through the reused ``Decoder``; a frame is delivered only when
    its FCS is valid, its channel is 1 (BHMS-CMP-001), its kind is status or telemetry and its payload is exactly one
    message (BHMS-CMP-002). Everything else is counted in ``stats`` and dropped; a corrupt frame never needs more than the
    next flag to resynchronise. ``tx_seq`` is the per-direction diagnostic counter (reset it on a new epoch).
    """

    def __init__(self, stream: ByteStream, *, max_pending: int = 1024, role: str = "gateway",
                 node_id: int | None = None) -> None:
        if role not in ("gateway", "endpoint"):
            raise ValueError("role is gateway or endpoint")
        self.role = role
        self.node_id = node_id
        self.stream = stream
        self.frame = _frame_module()
        self.decoder = self.frame.Decoder()
        self.session = 0
        self.tx_seq = 0
        self.stats: collections.Counter[str] = collections.Counter()
        self._wire = bytearray()
        self._inbox: asyncio.Queue[Incoming | None] = asyncio.Queue(max_pending)
        self._task: asyncio.Task[None] | None = None
        self.closed = False

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._pump(), name="bhms-compact-link")

    def send(self, message: Message | bytes, session: int | None = None, *, kind: int = CONTROL,
             channel: int | None = None, sequence: int | None = None,
             target_node: int | None = None) -> bytes:
        """Frame and write one payload; returns the wire bytes. ``session`` defaults to :attr:`session`."""
        payload = message if isinstance(message, bytes) else message.encode()
        dest_node = target_node if target_node is not None else self.node_id
        ch = channel if channel is not None else (CHANNEL_MULTIDROP if dest_node is not None else CHANNEL)
        if ch == CHANNEL_MULTIDROP:
            payload = wrap_multidrop(dest_node if dest_node is not None else 0, payload)
        seq = self.tx_seq if sequence is None else sequence
        wire = self.frame.encode(self.frame.Frame(kind, ch, self.session if session is None else session,
                                                  seq % 2**32, payload))
        if sequence is None:
            self.tx_seq = (self.tx_seq + 1) % 2**32
        if not self.closed:
            self.stream.write(wire, urgent=isinstance(message, Stop))
        self.stats["tx"] += 1
        return wire

    def reset_sequence(self) -> None:
        self.tx_seq = 0

    async def receive(self, timeout: float | None = None) -> Incoming | None:
        """The next valid frame, or None when ``timeout`` seconds pass; :class:`LinkClosed` at end of stream."""
        try:
            item = await asyncio.wait_for(self._inbox.get(), timeout)
        except asyncio.TimeoutError:
            return None
        if item is None:
            if not self._inbox.full():
                self._inbox.put_nowait(None)  # end of stream stays visible to every later receive
            raise LinkClosed("the byte stream ended")
        return item

    async def _pump(self) -> None:
        try:
            while True:
                chunk = await self.stream.read()
                if not chunk:
                    break
                for byte in chunk:
                    self._feed(byte)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a broken stream ends the link, the supervisor reopens it
            self.stats["stream-error"] += 1
        self.closed = True
        while self._inbox.full():
            self._inbox.get_nowait()
        self._inbox.put_nowait(None)

    def _feed(self, byte: int) -> None:
        event = self.decoder.feed(byte)
        self._wire.append(byte)
        if len(self._wire) > self.frame.MAX_WIRE and byte != self.frame.FLAG:
            self.stats["overlong"] += 1  # bytes without a flag: line noise, not a frame (the decoder bounds its own buffer too)
            self._wire = bytearray()
        if byte == self.frame.FLAG:
            wire, self._wire = bytes(self._wire), bytearray([byte])
            if event is not None:
                self._deliver(event, wire)
        elif event is not None:
            self._deliver(event, bytes(self._wire))

    def _deliver(self, event: tuple[str, Any], wire: bytes) -> None:
        if event[0] == "error":
            self.stats["frame-error"] += 1
            return
        frame = event[1]
        payload = frame.payload
        if self.node_id is not None:
            if frame.channel != CHANNEL_MULTIDROP:
                self.stats["other-channel"] += 1
                return
            try:
                rx_node, payload = unwrap_multidrop(payload)
            except CompactError:
                self.stats["malformed"] += 1
                return
            if rx_node != self.node_id and rx_node != NODE_BROADCAST:
                return
        elif frame.channel != CHANNEL:
            self.stats["other-channel"] += 1
            return
        kinds = (STATUS_KIND, TELEMETRY) if self.role == "gateway" else (CONTROL,)
        if frame.kind not in kinds:
            self.stats["wrong-kind"] += 1
            return
        try:
            message = decode(payload)
        except CompactError:
            self.stats["malformed"] += 1
            return
        from_gateway = message.__class__ in (HelloReq, Invoke, Cancel, Read, Stop, Query, Hold, RunPermit)
        if from_gateway != (self.role == "endpoint"):
            self.stats["wrong-direction"] += 1
            return
        self.stats["rx"] += 1
        try:
            self._inbox.put_nowait(Incoming(frame, message, wire))
        except asyncio.QueueFull:
            self.stats["overflow"] += 1

    async def close(self) -> None:
        self.closed = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self.stream.close()


__all__ = [name for name in dir() if not name.startswith("_") and name not in (
    "annotations", "asyncio", "collections", "contextlib", "math", "os", "struct", "Mapping", "Sequence", "dataclass",
    "field", "Decimal", "Any", "Protocol")]
