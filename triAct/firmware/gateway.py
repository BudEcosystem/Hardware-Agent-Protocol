"""Local BHMS device facade for one commissioned R4 rotary port.

Run `python -m triAct.firmware.gateway --tty PORT --profile WITNESS.json
--state-dir JOURNAL` over stdio (or --unix PATH). Obtain the witness at a physical
fixture/optical datum with the pod idle and its drive disengaged, including axis,
uid, boot, owner, encoder, invalid_edges, position, lower, upper, encoder_sign,
period_ms, max_move and phase_index. Units of position/lower/upper/max_move are motor
microsteps with the R4 1/8-step wiring. A separate per-stand profile is required
for each port. The program neither homes nor clears a hardware fault.
"""

import argparse
import asyncio
from contextlib import suppress
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import secrets

from bhms import Canceled, DeviceFault, DeviceLost, DeviceServer, Range, Schema
from .link import Mode, Op, PodLink, Refused, Request


@dataclass(frozen=True)
class Commission:
    axis: str
    uid: str
    boot: int
    owner: int
    encoder: int
    invalid_edges: int
    position: int
    lower: int
    upper: int
    encoder_sign: int
    period_ms: int
    max_move: int
    # Rotor phase at the commissioned position, relative to driver home.
    phase_index: int = 0
    upstream_backlash_pulses: int = 0
    initial_flank_pulses: int | None = None
    clutch_epoch: int | None = None

    def __post_init__(self):
        if not re.fullmatch(r"AX0[1-9]", self.axis) or not re.fullmatch(
            r"[0-9a-f]{24}", self.uid
        ):
            raise ValueError(
                "Expected AX01–AX09 and a 24-character lowercase silicon UID"
            )
        if self.initial_flank_pulses is None and self.upstream_backlash_pulses == 0:
            object.__setattr__(self, "initial_flank_pulses", 0)
        if (
            type(self.upstream_backlash_pulses) is not int
            or type(self.initial_flank_pulses) is not int
            or not 0 <= self.initial_flank_pulses <= self.upstream_backlash_pulses <= 64
        ):
            raise ValueError(
                "Characterize the upstream width in 0–64 pulses and its initial flank in 0–width."
            )
        if self.clutch_epoch is not None and (
            type(self.clutch_epoch) is not int
            or not 0 <= self.clutch_epoch < 0x7FFFFFFF
        ):
            raise ValueError("Invalid commissioned clutch epoch")
        if any(
            type(v) is not int
            for k, v in vars(self).items()
            if k not in {"axis", "uid", "clutch_epoch"}
        ):
            raise ValueError("Commissioned numeric fields must be integers")
        if not (
            0 < self.boot < 0xFFFFFFFF
            and 0 <= self.owner < 0xFFFFFFFF
            and -(1 << 31) <= self.encoder < (1 << 31)
            and 0 <= self.invalid_edges <= 0xFFFFFFFF
        ):
            raise ValueError("Invalid boot, owner or encoder witness")
        if (
            not self.lower <= self.position <= self.upper
            or not 5 <= self.upper - self.lower <= 100_000
        ):
            raise ValueError(
                "Expected a finite commissioned window containing the witnessed position"
            )
        if (
            not 0 <= self.phase_index < 32
            or self.encoder_sign not in (-1, 1)
            or not 2 <= self.period_ms <= 100
            or not 5 <= self.max_move <= 1500
        ):
            raise ValueError(
                "Invalid calibrated encoder sign, pulse period or per-move bound"
            )


def load_commission(path, *, simulated):
    fields = json.loads(Path(path).read_text())
    if not simulated and "phase_index" not in fields:
        raise ValueError(
            "Record the rotor phase at the mechanical datum (0–31) before enabling this physical drive."
        )
    return Commission(**fields)


class Axis:
    def __init__(self, port, profile, lease_live, switched_supply=False):
        self.switched_supply = switched_supply
        self.port, self.profile = port, profile
        self.lease_live = lease_live
        self.owner, self.encoder, self.position = (
            profile.owner,
            profile.encoder,
            profile.position,
        )
        self.valid = True
        self.phase_witness_used = False
        self.clutch_capable = None  # fixed by firmware image and verified pod boot
        self.flank = profile.initial_flank_pulses
        self.spindle_model = 0
        self.generation = 0
        self.tx_lock = asyncio.Lock()
        self.move_lock = asyncio.Lock()

    def model_witness(self):
        p = self.profile
        return dict(
            upstream_backlash_pulses=p.upstream_backlash_pulses,
            initial_flank_pulses=p.initial_flank_pulses,
            play_flank_pulses=self.flank,
            spindle_model_pulses=self.spindle_model,
            datum_encoder_edges=p.encoder,
            encoder_sign=p.encoder_sign,
            datum_pulses=p.position,
        )

    async def transaction(self, fn, *args, generation=None, **kwargs):
        # STOP can fence a queued mutation between any two wire transactions.
        # Keep the lock until even a cancelled thread's one transmission finishes.
        async with self.tx_lock:
            if generation is not None and generation != self.generation:
                raise Canceled(detail="Independent stop fenced the physical move")
            work = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
            try:
                return await asyncio.shield(work)
            except asyncio.CancelledError:
                with suppress(Exception):
                    await asyncio.shield(work)
                raise

    def identity(self, r):
        if r.uid != self.profile.uid or r.boot != self.profile.boot:
            self.valid = False
            raise DeviceFault(
                "Commissioned pod UID or boot changed",
                hint="Reidentify the port and witness the physical datum",
            )

    async def sample(self, generation=None):
        r = await self.transaction(self.port.read, generation=generation)
        self.identity(r)
        return r

    async def clutch_sample(self, generation=None, *, allow_new_boot=False):
        reading = await self.transaction(
            self.port.exchange,
            Request(Op.READ, sequence=secrets.randbits(32), a=82),
            generation=generation,
        )
        if (
            allow_new_boot
            and reading.uid == self.profile.uid
            and reading.boot != self.profile.boot
        ):
            self.valid = False
        else:
            self.identity(reading)
        if reading.boot == self.profile.boot:
            self.clutch_capable = reading.clutch_state not in (None, "unsupported")
            if self.clutch_capable and self.profile.clutch_epoch is None:
                self.valid = False
        return reading

    def clutch_matches(self, reading):
        return (
            reading.clutch_state == "engaged"
            and reading.clutch_epoch == self.profile.clutch_epoch
        )

    async def check_clutch(self, generation):
        if self.profile.clutch_epoch is None and self.clutch_capable is False:
            return
        reading = await self.clutch_sample(generation)
        if self.profile.clutch_epoch is None and self.clutch_capable is False:
            return
        if (
            not self.clutch_matches(reading)
            or reading.fault
            or reading.owner != self.owner
            or reading.encoder != self.encoder
            or reading.permit
            or reading.mode != Mode.IDLE
        ):
            self.valid = False
            raise DeviceFault(
                "Clutch, guarded reference or idle state changed; independently witness the current physical datum"
            )

    def invariant(self, r, *, rest=False, rail_released=False):
        p = self.profile
        if (
            r.owner != self.owner
            or r.invalid_edges != p.invalid_edges
            or r.fault
            or not (0 <= r.vm_mv < 1000 if rail_released else r.vm_mv >= 9000)
            or (rest and (r.mode != Mode.IDLE or r.permit or r.encoder != self.encoder))
        ):
            self.valid = False
            raise DeviceFault(
                f"Pod ownership, encoder witness, supply, fault or idle state changed on {p.axis} "
                f"(owner {r.owner}/{self.owner}, invalid edges {r.invalid_edges}/{p.invalid_edges}, "
                f"motor {r.vm_mv} mV, expected {'off' if rail_released else 'on'}, "
                f"mode {r.mode.name}, fault {r.fault}, permit {r.permit})",
                hint="Observe the stand, remove motor energy and commission a fresh physical reference",
            )

    async def hold_off(self, *, owner_only=False, generation=None):
        # Explicit stop is permitted for the bound physical unit even if it has
        # faulted/rebooted. Cleanup for this operation must not stop a new owner.
        async with self.tx_lock:

            def stop_sequence():
                before = self.port.read()
                if before.uid != self.profile.uid or (
                    owner_only
                    and (before.boot != self.profile.boot or before.owner != self.owner)
                ):
                    raise DeviceLost(
                        "Cannot attribute stop to the commissioned pod/owner"
                    )
                result = self.port.stop()
                after = self.port.read()
                if (
                    after.uid != before.uid
                    or after.boot != before.boot
                    or after.owner != before.owner
                    or result.uid != before.uid
                    or result.boot != before.boot
                    or result.owner != before.owner
                    or result.permit
                    or after.permit
                    or after.mode not in (Mode.IDLE, Mode.TRIPPED)
                ):
                    raise DeviceLost("Drive inhibit could not be confirmed")
                return after

            if generation is not None and generation != self.generation:
                raise Canceled(detail="Physical move was stopped independently")
            work = asyncio.create_task(asyncio.to_thread(stop_sequence))
            try:
                return await asyncio.shield(work)
            except asyncio.CancelledError:
                with suppress(Exception):
                    await asyncio.shield(work)
                raise

    async def stop(self):
        self.generation += 1
        self.valid = False
        if self.switched_supply:
            await self.transaction(self.port.withdraw)
        return await self.hold_off()

    async def move(self, ctx, pulses, *, trim=False):
        async with self.move_lock:
            return await self._move(ctx, pulses, trim)

    async def _move(self, ctx, pulses, trim, *, expected_generation=None, before_train=None):
        p = self.profile
        if not self.valid:
            raise DeviceFault(
                "This port requires a fresh commissioned witness",
                effect="none",
                proof="No command transmitted",
            )
        target = self.position + pulses
        lo, hi = (1, 4) if trim else (5, p.max_move)
        if not lo <= abs(pulses) <= hi or not p.lower <= target <= p.upper:
            raise DeviceFault(
                "Requested move exceeds the witnessed pulse window or its measurable increment",
                code="OUT_OF_RANGE",
                effect="none",
                proof="Bounds checked before transmission",
            )
        gen = self.generation
        await self.check_clutch(
            gen
        )  # motor supply still released on a switched station
        if not self.switched_supply:
            return await self._drive(ctx, pulses, trim, target, gen)
        try:
            await self.transaction(
                self.port.start_supply,
                self.profile,
                self.owner,
                self.encoder,
                generation=gen,
                **({"expected_generation": expected_generation} if expected_generation is not None else {}),
            )
            result = await self._drive(ctx, pulses, trim, target, gen, before_train=before_train)
        except Exception as exc:
            from .hub.transport import HubError, Outcome

            if (
                isinstance(exc, HubError)
                and exc.status == Outcome.BUSY
                and self.port.window is None
            ):
                raise DeviceFault(
                    "Another axis owns the motor supply",
                    effect="none",
                    proof="Hub refused to energize this port",
                ) from exc
            self.valid = False
            if isinstance(exc, HubError) and exc.status in (
                Outcome.STALE,
                Outcome.NO_REPLY,
                Outcome.RAIL_OFF,
                Outcome.INTERLOCK,
            ):
                raise DeviceLost(
                    f"Carrier {exc.status.name}; a new physical witness is required."
                ) from exc
            raise
        except asyncio.CancelledError:
            self.valid = False
            raise
        finally:
            try:
                off = await self.transaction(self.port.power_off)
            except BaseException:
                self.valid = False
                raise
        if off is None or gen != self.generation:
            self.valid = False
            raise DeviceLost("Motor supply ownership changed during release")
        if p.upstream_backlash_pulses or p.clutch_epoch is not None:
            # Motor VM release can unload the shaft. Confirm the same owner's
            # encoder, electrical witness and idle status after that last transition.
            try:
                released = await self.sample(gen)
                self.invariant(released, rest=True, rail_released=True)
                if (
                    released.phase_known is not True
                    or released.bridge_enabled is not False
                    or released.phase_index
                    != (p.phase_index + target - p.position) % 32
                ):
                    raise DeviceLost(
                        "The commissioned phase changed after motor supply release."
                    )
                await self.check_clutch(gen)
                off = released.vm_mv
            except BaseException:
                self.valid = False
                raise
        result.update(hub_port=self.profile.axis, vm_off_mv=off)
        return result

    async def check_play_model(self, witness, flank, spindle, generation):
        diagnostic = await self.transaction(
            self.port.exchange,
            Request(Op.READ, sequence=secrets.randbits(32), a=81),
            generation=generation,
        )
        self.identity(diagnostic)
        self.invariant(diagnostic)
        if (
            diagnostic.mode != witness.mode
            or diagnostic.permit != witness.permit
            or diagnostic.bridge_enabled is not witness.permit
            or diagnostic.phase_known is not True
            or diagnostic.phase_index != witness.phase_index
            or diagnostic.sequence != witness.sequence
            or diagnostic.encoder != witness.encoder
            or diagnostic.position != witness.position
            or (
                diagnostic.play_width,
                diagnostic.play_flank,
                diagnostic.modeled_spindle,
            )
            != (self.profile.upstream_backlash_pulses, flank, spindle)
        ):
            if witness.mode == Mode.READY:
                raise DeviceFault(
                    "Pod did not confirm the commissioned backlash and spindle model.",
                    effect="none",
                    proof="No MOVE was transmitted",
                )
            raise DeviceLost(
                "Pod's applied backlash and spindle model did not match its settled witness."
            )

    async def _drive(self, ctx, pulses, trim, target, gen, *, before_train=None):
        p = self.profile
        initial = await self.sample(gen)
        self.invariant(initial, rest=True)
        if (
            initial.phase_known is None
            or initial.bridge_enabled is not False
            or (self.phase_witness_used and not initial.phase_known)
        ):
            self.valid = False
            raise DeviceFault(
                "The electrical phase witness is unavailable or changed while the drive was off."
            )
        if ctx.cancelled.is_set() or not self.lease_live(ctx):
            raise Canceled(effect="none", detail="Cancelled before claim")
        started = False
        next_seq = 0

        async def send(op, a=0, b=0, c=0):
            nonlocal next_seq
            if ctx.cancelled.is_set() or not self.lease_live(ctx):
                raise Canceled(detail="Operation cancelled during physical sequence")
            next_seq += 1
            r = await self.transaction(
                self.port.exchange,
                Request(op, p.boot, self.owner, next_seq, a, b, c),
                generation=gen,
            )
            self.identity(r)
            self.invariant(r)
            if r.sequence != next_seq:
                raise DeviceLost("Pod returned an unexpected command sequence")
            return r

        try:
            claim = await self.transaction(
                self.port.exchange,
                Request(
                    Op.CLAIM,
                    p.boot,
                    self.owner,
                    secrets.randbelow(0xFFFFFFFF) + 1,
                    1000,
                    -(1 + p.clutch_epoch) if p.clutch_epoch is not None else 0,
                    self.encoder if p.clutch_epoch is not None else 0,
                ),
                generation=gen,
            )
            self.identity(claim)
            self.owner = claim.owner
            if (
                claim.mode != Mode.CLAIMED
                or claim.sequence != 0
                or claim.encoder != self.encoder
            ):
                raise DeviceFault("Encoder or ownership changed during claim")
            self.invariant(claim)
            phase = (p.phase_index + self.position - p.position) % 32
            width = p.upstream_backlash_pulses
            new_flank = min(width, max(0, self.flank + pulses))
            spindle_delta = pulses - (new_flank - self.flank)
            spindle_target = self.spindle_model + spindle_delta
            reference_code = phase + 32 * (self.flank + 65 * width)
            if (width or p.clutch_epoch is not None) and self.phase_witness_used:
                # Close the interval between the passive idle READ and PHASE_REFERENCE.
                reference_code |= 1 << 18
            ref = await send(
                Op.PHASE_REFERENCE,
                p.lower - self.position,
                p.upper - self.position,
                p.encoder_sign * (reference_code + 1),
            )
            if (
                ref.phase_index != phase
                or ref.mode != Mode.READY
                or ref.encoder != self.encoder
                or ref.position != 0
            ):
                raise DeviceFault("Physical reference changed during acquisition")
            if width:
                await self.check_play_model(ref, self.flank, 0, gen)
            self.phase_witness_used = True
            if before_train:
                await before_train()
            started = True
            announced = await send(Op.MOVE, pulses, p.period_ms)
            move_seq = announced.move_sequence
            if move_seq != next_seq:
                raise DeviceLost("No matching physical move acknowledgment")
            await ctx.running("Pod accepted the finite pulse train")
            while True:
                if await ctx.wait_cancelled(0.020) or not self.lease_live(ctx):
                    raise Canceled(detail="Cancelled during the pulse train")
                r = await self.sample(gen)
                self.invariant(r)
                if r.sequence != next_seq or r.move_sequence != move_seq:
                    raise DeviceLost(
                        "Wire ownership or move sequence changed while observing motion"
                    )
                if r.mode == Mode.HOLD and r.remaining == 0:
                    break
                if r.mode not in (Mode.WAKING, Mode.MOVING, Mode.SETTLING):
                    raise DeviceFault("Unexpected pod motion state")
                if r.lease_ms < 500:
                    await send(Op.RENEW, 1000)
            delta = (r.encoder - self.encoder) * p.encoder_sign
            absolute_delta = (r.encoder - p.encoder) * p.encoder_sign
            if (
                r.position != pulses
                or r.phase_index != (phase + pulses) % 32
                or not r.permit
                or delta * spindle_delta < 0
                or (spindle_delta == 0 and delta != 0)
                or (abs(spindle_delta) >= 5 and delta == 0)
                or abs(delta * 75 - spindle_delta * 17) > 75
                or abs(absolute_delta * 75 - spindle_target * 17) > 75
            ):
                raise DeviceFault(
                    "Output spindle motion did not confirm the pulse target",
                    partial=f"Wire position {r.position}, encoder delta {delta}",
                )
            if width:
                await self.check_play_model(r, new_flank, spindle_delta, gen)
            local_release = self.switched_supply and p.axis == "AX09"
            if local_release:
                # End the qualified HOLD before the loader disconnects VM.
                # STOP can still cut energy immediately during any command.
                release = await send(Op.RELEASE)
                if (
                    release.mode != Mode.IDLE
                    or release.permit
                    or release.encoder != r.encoder
                ):
                    raise DeviceLost(
                        "AX09 did not acknowledge release at the measured spindle position"
                    )
                await self.transaction(self.port.wait_voltage, False, generation=gen)
                inhibited = await self.sample(gen)
            else:
                inhibited = await self.hold_off(owner_only=True, generation=gen)
            self.invariant(inhibited, rail_released=local_release)
            if inhibited.encoder != r.encoder or inhibited.mode != Mode.IDLE:
                raise DeviceFault("Spindle moved during drive release")
            if trim:
                # A sub-edge pulse train can be confirmed only by the outer imaging loop.
                observation = await ctx.read("spindle_edges", fresh=True)
                measured = (
                    observation.get("value")
                    if observation.get("quality") == "valid"
                    else None
                )
            else:
                measured = await ctx.verify(
                    "spindle_edges", lambda value: value == r.encoder
                )
            confirmed = await self.sample(gen)
            self.invariant(confirmed, rail_released=local_release)
            if (
                confirmed.mode != Mode.IDLE
                or confirmed.phase_known is not True
                or confirmed.bridge_enabled is not False
                or confirmed.phase_index != (phase + pulses) % 32
                or confirmed.permit
                or confirmed.encoder != r.encoder
                or measured != r.encoder
                or ctx.cancelled.is_set()
                or not self.lease_live(ctx)
                or self.generation != gen
            ):
                raise DeviceLost("Fresh post-release spindle observation changed")
            self.encoder, self.position = r.encoder, target
            if not self.switched_supply:
                await self.check_clutch(gen)
            self.flank, self.spindle_model = new_flank, spindle_target
            return {
                "absolute_pulses": target,
                "encoder_edges": r.encoder,
                "delta_edges": delta,
                "motor_permit": False,
                **(self.model_witness() if width else {}),
            }
        except BaseException as exc:
            self.valid = False
            # Never retry MOVE. A lost acknowledgment can hide a real partial
            # effect. STOP is a distinct idempotent inhibition request.
            if gen == self.generation:
                try:
                    await self.hold_off(owner_only=True)
                except Exception as off_error:
                    if not isinstance(exc, asyncio.CancelledError):
                        raise DeviceLost(
                            "Physical outcome or inhibit unknown after link/ownership failure"
                        ) from off_error
            if isinstance(exc, Refused):
                raise DeviceFault(
                    str(exc),
                    partial="A pulse train may have started" if started else None,
                ) from exc
            raise


def device_server(port, profile, state_dir, *, simulated=False, switched_supply=False, stage_navigation=None):
    name = "triact-" + profile.axis.lower()
    srv = DeviceServer(name, state_dir=state_dir, durability="full")

    def lease_live(ctx):
        # The SDK notifies actions of expiry/revocation. Explicit release also
        # fences continued motion even before another principal acquires the port.
        lease = srv.leases.get(ctx.lease_id)
        return bool(
            lease
            and lease.state == "active"
            and lease.fence == ctx.fence
            and lease.principal == ctx.principal
        )

    axis = Axis(port, profile, lease_live, switched_supply)
    dev = srv.device(
        name,
        resources=[name],
        capabilities=["triact.axis.rotary"],
        description=f"{profile.axis} commissioned rotary spindle; this sensor cannot observe cuff-to-knob slip.",
    )
    evidence = "simulated" if simulated else "measured"

    if switched_supply and profile.axis in ("AX01", "AX02"):

        @dev.property(
            schema={
                "inputs": Range(0, 255, integer=True, unit="1"),
                "active": Range(0, 9, integer=True, unit="1"),
                "global_ok": bool,
                "focus_ok": bool,
                "stop_ok": bool,
                "lower_ok": bool,
                "upper_ok": bool,
                "vin_ok": bool,
                "watchdog_ok": bool,
                "evidence": str,
            },
            evidence=evidence,
            validity_ms=50,
        )
        async def focus_interlocks():
            """Read the carrier latch and both independently wired end loops with a fresh INFO."""
            h = await asyncio.to_thread(port.hub.info)
            names = (
                "global_ok",
                "focus_ok",
                "stop_ok",
                "lower_ok",
                "upper_ok",
                "vin_ok",
                "watchdog_ok",
            )
            return dict(
                inputs=h.inputs,
                active=h.active,
                evidence=evidence,
                **{name: bool(h.inputs & (1 << i)) for i, name in enumerate(names)},
            )

    model_fields = {
        name: Range(None, None, integer=True, unit="1") for name in axis.model_witness()
    }

    clutch_fields = {
        "clutch_required": bool,
        "clutch_state": str,
        "clutch_epoch": Range(-1, 0x7FFFFFFF, integer=True, unit="1"),
    }

    def clutch_values(r):
        return dict(
            clutch_required=profile.clutch_epoch is not None
            or r.clutch_state not in (None, "unsupported"),
            clutch_state=r.clutch_state or "unsupported",
            clutch_epoch=r.clutch_epoch
            if r.clutch_state not in (None, "unsupported")
            else -1,
        )

    @dev.property(
        schema={
            **clutch_fields,
            "axis": str,
            "uid": str,
            "boot": Range(0, None, integer=True, unit="1"),
            "encoder_edges": Range(None, None, integer=True, unit="1"),
            "motor_permit": bool,
            "vm_mv": Range(0, None, integer=True, unit="mV"),
        },
        evidence=evidence,
        # Passive host telemetry crosses the serial carrier and the BHMS service.
        # Use the same readout window as commissioned_state. Powered commands
        # check a fresh physical sample against the epoch at the pod itself.
        validity_ms=50,
    )
    async def clutch_state():
        """Raw fork interval and takeover history, including after a drive fault."""
        r = await axis.clutch_sample(allow_new_boot=True)
        return dict(
            axis=profile.axis,
            uid=r.uid,
            boot=r.boot,
            encoder_edges=r.encoder,
            motor_permit=r.permit,
            vm_mv=r.vm_mv,
            **clutch_values(r),
        )

    @dev.property(
        schema={
            **model_fields,
            **(clutch_fields if profile.clutch_epoch is not None else {}),
            "axis": str,
            "uid": str,
            "boot": Range(0, None, integer=True, unit="1"),
            "reference_valid": bool,
            "absolute_pulses": Range(None, None, integer=True, unit="1"),
            "encoder_edges": Range(None, None, integer=True, unit="1"),
            "encoder_evidence": str,
            "lower": Range(None, None, integer=True, unit="1"),
            "upper": Range(None, None, integer=True, unit="1"),
            "max_move": Range(0, None, integer=True, unit="1"),
            "period_ms": Range(2, 100, integer=True, unit="ms"),
            "datum_phase_index": Range(0, 31, integer=True, unit="1"),
            "motor_permit": bool,
            "vm_mv": Range(0, None, integer=True, unit="mV"),
        },
        evidence="reported",
        validity_ms=50,
    )
    async def commissioned_state():
        """One idle spindle observation and its last referenced command position in microsteps."""
        async with axis.move_lock:
            r = await axis.sample()
            extra = {}
            if profile.clutch_epoch is None and axis.clutch_capable is None:
                await axis.clutch_sample()
            if profile.clutch_epoch is not None:
                observed = await axis.clutch_sample()
                extra = clutch_values(observed)
                if not axis.clutch_matches(observed) or (
                    r.owner,
                    r.sequence,
                    r.encoder,
                    r.permit,
                    r.mode,
                    r.fault,
                    r.invalid_edges,
                ) != (
                    observed.owner,
                    observed.sequence,
                    observed.encoder,
                    observed.permit,
                    observed.mode,
                    observed.fault,
                    observed.invalid_edges,
                ):
                    axis.valid = False
            if (
                r.owner != axis.owner
                or r.encoder != axis.encoder
                or r.invalid_edges != profile.invalid_edges
                or r.fault
                or r.permit
                or r.mode != Mode.IDLE
                or (
                    axis.phase_witness_used
                    and (
                        r.phase_known is not True
                        or r.phase_index
                        != (profile.phase_index + axis.position - profile.position) % 32
                    )
                )
                or (switched_supply and r.vm_mv >= 1000)
            ):
                axis.valid = False
            return dict(
                axis=profile.axis,
                uid=r.uid,
                boot=r.boot,
                reference_valid=axis.valid,
                **extra,
                **axis.model_witness(),
                absolute_pulses=axis.position,
                encoder_edges=r.encoder,
                encoder_evidence=evidence,
                lower=profile.lower,
                upper=profile.upper,
                max_move=profile.max_move,
                period_ms=profile.period_ms,
                datum_phase_index=profile.phase_index,
                motor_permit=bool(r.permit),
                vm_mv=r.vm_mv,
            )

    @dev.property(evidence=evidence, unit="1", validity_ms=50, max_rate_hz=100)
    async def spindle_edges() -> int:
        """Raw output-spindle quadrature count, retained only within this pod boot."""
        return (await axis.sample()).encoder

    @dev.property(evidence="reported", validity_ms=50)
    async def motor_permit() -> bool:
        return (await axis.sample()).permit

    @dev.property(evidence=evidence, unit="mV", validity_ms=50)
    async def motor_voltage() -> int:
        """Motor rail measured at the commissioned pod, downstream of its switch."""
        return (await axis.sample()).vm_mv

    pulse_range = Range(-profile.max_move, profile.max_move, integer=True, unit="1")
    output = Schema(
        {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "absolute_pulses",
                "encoder_edges",
                "delta_edges",
                "motor_permit",
                *(model_fields if profile.upstream_backlash_pulses else ()),
            ],
            "properties": {
                "absolute_pulses": {"type": "integer", "x-bhms-unit": "1"},
                "encoder_edges": {"type": "integer", "x-bhms-unit": "1"},
                "delta_edges": {"type": "integer", "x-bhms-unit": "1"},
                "motor_permit": {"type": "boolean"},
                **(
                    {
                        name: {"type": "integer", "x-bhms-unit": "1"}
                        for name in model_fields
                    }
                    if profile.upstream_backlash_pulses
                    else {}
                ),
                **(
                    {
                        "hub_port": {"type": "string"},
                        "vm_off_mv": {"type": "integer", "x-bhms-unit": "mV"},
                    }
                    if switched_supply
                    else {}
                ),
            },
        }
    )

    @dev.action(
        effect="hazardous",
        idempotency="relative",
        requires_lease=True,
        cancel="supported",
        on_lease_loss="cancel",
        max_duration_ms=profile.max_move * profile.period_ms + 5000,
        completion_evidence="reported" if simulated else "measured",
        verified_by=["spindle_edges"],
        output=output,
    )
    async def move_relative(ctx, pulses: pulse_range):
        """Move within the commissioned absolute window, verify spindle motion, then inhibit the motor."""
        return await axis.move(ctx, pulses)

    @dev.action(
        effect="hazardous",
        idempotency="relative",
        requires_lease=True,
        cancel="supported",
        on_lease_loss="cancel",
        max_duration_ms=4 * profile.period_ms + 5000,
        completion_evidence="reported",
        output=output,
    )
    async def trim_relative(ctx, pulses: Range(-4, 4, integer=True, unit="1")):
        """Issue 1–4 signed microsteps. Encoder movement can be zero; confirm displacement from the image."""
        return await axis.move(ctx, pulses, trim=True)

    if stage_navigation is not None and profile.axis in ("AX03", "AX04"):
        from .stage_navigation import result_schema as stage_result_schema
        @dev.property(schema={"digest": str, "max_observation_age_ms": Range(1,10000,integer=True,unit="ms"),
                      **{k: Range(None, None, unit="mm") for k in
                      ("x_min", "x_max", "y_min", "y_max", "settled_drift", "backlash")}}, evidence="reported")
        def stage_travel_calibration():
            travel = stage_navigation.travel
            bounds = travel["limits_mm"]
            return dict(digest=stage_navigation.digest, x_min=bounds["x"][0], x_max=bounds["x"][1],
                        y_min=bounds["y"][0], y_max=bounds["y"][1], settled_drift=travel["settled_drift_mm"],
                        backlash=travel["backlash_mm"],max_observation_age_ms=travel["max_observation_age_ms"])

        @dev.action(effect="hazardous", idempotency="relative", requires_lease=True,
                    cancel="supported", on_lease_loss="cancel", max_duration_ms=30000,
                    completion_evidence="reported", output=Schema(stage_result_schema()))
        async def approach_stage_coordinate(ctx, target_mm: Range(None, None, unit="mm"),
                                            tolerance_mm: Range(0, None, unit="mm")):
            """Observe the physical stage, approach one coordinate with one bounded train, then photograph both axes."""
            return await stage_navigation.goto(axis, ctx, target_mm, tolerance_mm)

    @dev.on_stop(evidence="reported", max_duration_ms=round(port.timeout * 4000) + 700)
    async def halt(ctx):
        await axis.stop()

    return srv, axis


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tty", required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Read identity, status and encoder once without issuing a motion command",
    )
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--unix", type=Path)
    parser.add_argument(
        "--simulated",
        action="store_true",
        help="Label native emulator observations simulated",
    )
    args = parser.parse_args()
    if args.inspect:
        with PodLink(args.tty) as port:
            regular = port.read()
            clutch = port.exchange(
                Request(Op.READ, sequence=secrets.randbits(32), a=82)
            )
            if (regular.uid, regular.boot) != (clutch.uid, clutch.boot):
                raise RuntimeError("Pod identity changed during inspection")
            print(
                json.dumps(
                    {
                        **asdict(regular),
                        "clutch_state": clutch.clutch_state or "unsupported",
                        "clutch_epoch": clutch.clutch_epoch,
                    },
                    indent=2,
                )
            )
        return
    if args.profile is None or args.state_dir is None:
        parser.error("Serving a physical port requires --profile and --state-dir")
    profile = load_commission(args.profile, simulated=args.simulated)
    with PodLink(args.tty) as port:
        srv, axis = device_server(
            port, profile, args.state_dir, simulated=args.simulated
        )
        try:
            srv.run("unix:" + str(args.unix) if args.unix else None)
        finally:
            if axis.owner != profile.owner:
                # Synchronous exit after DeviceServer.run closed its own event loop.
                # Do not blindly stop a port now owned by another controller.
                with suppress(OSError, RuntimeError, ValueError):
                    r = port.read()
                    if (r.uid, r.boot, r.owner) == (
                        profile.uid,
                        profile.boot,
                        axis.owner,
                    ):
                        port.stop()


if __name__ == "__main__":
    main()
