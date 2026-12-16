"""Exclusive USB session to a TriAct bench carrier and its commissioned pod ports."""

from binascii import crc_hqx
from contextlib import suppress
from dataclasses import dataclass
from enum import IntEnum
import secrets
import struct
import time
from threading import RLock

from ..link import MANUAL_FAULT, Mode, Op, Refused, Reply, Request, SerialPort, Status


class Command(IntEnum):
    INFO = 1
    TAKE = 2
    FORWARD = 3
    DROP = 4


class Outcome(IntEnum):
    OK = 0
    INVALID = 1
    STALE = 2
    INTERLOCK = 3
    BUSY = 4
    RAIL_OFF = 5
    NO_REPLY = 6


@dataclass(frozen=True)
class HubState:
    generation: int
    sequence: int
    active: int
    ttl_ms: int
    inputs: int
    adc: tuple[int, int, int]
    loader_stop_pending: bool = False
    stage_recovery_revision: int | None = None


class HubError(RuntimeError):
    def __init__(self, status, state):
        self.status, self.state = status, state
        super().__init__(
            f"Hub reported {status.name}, requested power port {state.active}"
        )


class HubConnection:
    def __init__(self, path, *, timeout=0.25):
        self.serial = SerialPort(path, timeout=timeout)
        self.lock = RLock()
        self.state = None
        self.owns_supply = False
        try:
            self.info()
        except BaseException:
            self.serial.close()
            raise

    def close(self):
        # The port's finite watchdog also cuts VM if a disconnected cable loses this request.
        with self.lock:
            if self.serial.fd >= 0:
                try:
                    if self.owns_supply:
                        with suppress(OSError, RuntimeError):
                            self.command(Command.DROP, 0)
                finally:
                    self.serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def info(self):
        return self.command(Command.INFO, 0)[0]

    def command(self, op, port, payload=bytes(32), *, expected_generation=None):
        if len(payload) != 32:
            raise ValueError("Forwarded payload must contain exactly 32 bytes")
        with self.lock:
            if op == Command.INFO or (op == Command.DROP and port == 0):
                gen, seq = 0, secrets.randbits(32)
            else:
                if self.state is None:
                    self.info()
                gen, seq = self.state.generation, self.state.sequence + 1
                if expected_generation is not None and expected_generation != gen:
                    raise HubError(Outcome.STALE, self.state)
            body = struct.pack("<2sBBB3xQI32s", b"TH", 1, op, port, gen, seq, payload)
            tag = crc_hqx(body, 0xFFFF)

            def match(frame):
                if crc_hqx(frame[:100], 0xFFFF) != int.from_bytes(
                    frame[100:], "little"
                ):
                    raise ValueError("Damaged hub reply")
                if (
                    frame[3] != op
                    or frame[4] != port
                    or struct.unpack_from("<I", frame, 16)[0] != seq
                    or struct.unpack_from("<H", frame, 30)[0] != tag
                ):
                    return None
                status = Outcome(frame[5])
                state = HubState(
                    struct.unpack_from("<Q", frame, 8)[0],
                    struct.unpack_from("<I", frame, 96)[0],
                    frame[20],
                    struct.unpack_from("<H", frame, 22)[0],
                    struct.unpack_from("<H", frame, 6)[0],
                    struct.unpack_from("<3H", frame, 24),
                    bool(frame[21]),
                    frame[35] if op == Command.INFO and status == Outcome.OK
                    and frame[32:35] == b"SRH" else None,
                )
                return status, state, bytes(frame[32:96])

            previously_owned = self.owns_supply
            if op == Command.TAKE:
                self.owns_supply = True  # a lost reply can hide a successful grant
            try:
                status, self.state, downstream = self.serial.frame(
                    body + struct.pack("<H", tag), b"TS\x01", 102, match
                )
            except (OSError, RuntimeError):
                self.state = None
                raise
            if self.state.active == 0:
                self.owns_supply = False
            if status != Outcome.OK:
                if op == Command.TAKE and self.state.active:
                    self.owns_supply = previously_owned
                raise HubError(status, self.state)
            return self.state, downstream

    def port(self, number):
        if type(number) is not int or not 1 <= number <= 9:
            raise ValueError("Select an installed port from 1 through 9")
        return HubPort(self, number)


class HubPort:
    def __init__(self, hub, number):
        self.hub, self.number = hub, number
        self.timeout = hub.serial.timeout
        self.window = None

    def start_supply(self, profile, owner, encoder, *, expected_generation=None, manual_recovery=False):
        if profile.axis != f"AX{self.number:02d}":
            raise ValueError("Commissioning profile belongs to another port")
        with self.hub.lock:
            state = self.hub.info()
            if state.active:
                raise HubError(Outcome.BUSY, state)
            if expected_generation is not None and state.generation != expected_generation:
                raise HubError(Outcome.STALE, state)
            witness = self.read()
            manual = (
                manual_recovery and self.number in (3, 4) and profile.clutch_epoch is not None
                and witness.mode == Mode.TRIPPED and witness.fault == MANUAL_FAULT
                and witness.bridge_enabled is False and witness.phase_known is False
            )
            if (
                (
                    witness.uid,
                    witness.boot,
                    witness.owner,
                    witness.encoder,
                    witness.invalid_edges,
                )
                != (profile.uid, profile.boot, owner, encoder, profile.invalid_edges)
                or witness.permit
                or not (manual or (witness.mode == Mode.IDLE and not witness.fault))
                or witness.vm_mv >= 1000
            ):
                raise RuntimeError(
                    "Pod identity, datum, idle state or measured off-rail voltage disagrees with commissioning"
                )
            self.witness = (profile.uid, profile.boot)
            try:
                self.power_on(state.generation)
            except BaseException:
                with suppress(Exception):
                    self.withdraw()
                raise
        try:
            if self.number == 9:
                self.enable_auxiliary()
            self.wait_voltage(True)
        except BaseException:
            with suppress(Exception):
                self.withdraw()
            raise

    def enable_auxiliary(self):
        """Claim the condenser's local permit inside an already-owned EXT grant."""
        from triAct.loader.client import HubLoader, Op as LoaderOp

        epoch = self.window
        if self.number != 9 or epoch is None:
            raise RuntimeError(
                "AX09 needs an owned EXT supply before enabling the local motor rail."
            )
        loader = HubLoader(self.hub, epoch)
        deadline = time.monotonic() + 0.25
        while True:
            ready = loader.command(LoaderOp.READ)
            if ready.condenser_power_ready and ready.aux_epoch:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "Loader did not observe a new powered EXT window and closed hard chain."
                )
            time.sleep(0.005)
        nonce = secrets.randbelow(0xFFFFFFFF) + 1
        permit = loader.command(
            LoaderOp.AUX_ENABLE,
            boot=ready.boot,
            owner=nonce,
            sequence=ready.aux_epoch,
            argument=1500,
        )
        if (
            permit.status
            or permit.boot != ready.boot
            or permit.aux_epoch != ready.aux_epoch
            or permit.aux_owner != nonce
            or not permit.aux_permit
            or permit.owner
        ):
            raise RuntimeError(
                "The loader refused the dedicated condenser motor permit."
            )

    def wait_voltage(self, powered):
        deadline = time.monotonic() + 0.25
        while True:
            reading = self.read()
            if (
                (reading.uid, reading.boot) != self.witness
                or reading.permit
                or reading.mode not in (Mode.IDLE, Mode.TRIPPED)
            ):
                raise RuntimeError(
                    "Pod identity or inhibit changed during relay switching"
                )
            reached = reading.vm_mv >= 9300 if powered else reading.vm_mv < 1000
            if reached:
                return reading.vm_mv
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "Measured motor rail did not reach the requested voltage"
                )
            time.sleep(0.005)

    def power_on(self, baseline_generation, *, stage_exchange=False):
        with self.hub.lock:
            if getattr(self.hub,"stage_dock_check",None) and not stage_exchange:
                if getattr(self.hub,"stage_dock_reserved",False) or not self.hub.stage_dock_check():
                    raise RuntimeError("The XY dock is retained, unknown or reserved for cassette exchange.")
            if self.window is not None:
                raise RuntimeError("This port already owns a request")
            # Retain the attempted generation even if the TAKE acknowledgement is lost.
            self.window = baseline_generation
            state, _ = self.hub.command(
                Command.TAKE, self.number, expected_generation=baseline_generation
            )
            if state.active != self.number:
                raise RuntimeError(
                    "Requested relay output did not match the selected port"
                )
            self.window = state.generation

    def withdraw(self):
        """Release only the grant this port obtained, even during an in-flight move."""
        with self.hub.lock:
            epoch, self.window = self.window, None
            if epoch is None:
                return False
            state = self.hub.info()
            if state.generation == epoch and state.active == self.number:
                released, _ = self.hub.command(
                    Command.DROP, self.number, expected_generation=epoch
                )
                if released.active:
                    raise RuntimeError("Hub retained a relay request after release")
            elif state.active == self.number:
                raise HubError(Outcome.STALE, state)
            return True

    def power_off(self):
        if self.withdraw():
            return self.wait_voltage(False)
        return None

    def read(self):
        return self.exchange(Request(Op.READ, sequence=secrets.randbits(32), a=80))

    def stop(self):
        return self.exchange(Request(Op.STOP, sequence=secrets.randbits(32)))

    def exchange(self, req):
        with self.hub.lock:
            authenticated = req.op not in (Op.READ, Op.STOP)
            if authenticated and self.window is None:
                raise HubError(Outcome.RAIL_OFF, self.hub.info())
            encoded = req.encode()
            _, data = self.hub.command(
                Command.FORWARD,
                self.number,
                encoded,
                expected_generation=self.window if authenticated else None,
            )
            reply = Reply.decode(data)
            if (reply.op, reply.echo, reply.request_tag) != (
                req.op,
                req.sequence,
                int.from_bytes(encoded[-2:], "little"),
            ):
                raise ValueError("Uncorrelated downstream pod reply")
            if reply.status not in (Status.OK, Status.DUPLICATE):
                raise Refused(reply)
            if authenticated and (
                reply.boot != req.boot
                or reply.owner != req.owner + int(req.op == Op.CLAIM)
            ):
                raise RuntimeError("Downstream boot or owner changed")
            return reply
