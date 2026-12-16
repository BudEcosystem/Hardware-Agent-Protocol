"""Metric stage positioning from independent carriage, rotor and clutch measurements."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
import hashlib
import math
from pathlib import Path
import secrets
import time

from bhms import Canceled, DeviceFault, DeviceLost
from triAct.loader.client import HubLoader, Op as LoaderOp
from triAct.loader.endpoint import occupied, on, selected
from triAct.stage_datum.observation import (
    StageReaders,
    configuration,
    retain_stage_archive,
)
from .link import Mode, Op, Request, probe_reference_code, MANUAL_FAULT
from triAct.stage_datum.reader import canonical

XY = ("AX03", "AX04")


@dataclass(frozen=True)
class Station:
    generation: int
    surroundings: tuple


def coordinate(axis):
    return {"AX03": "x", "AX04": "y"}[axis]


def result_schema():
    from triAct.stage_datum.endpoint import result_schema as carriage_schema

    distance = {"type": "number", "x-bhms-unit": "mm"}
    integer = {"type": "integer", "x-bhms-unit": "1"}
    exposure = carriage_schema()
    exposure["properties"]["operation_id"] = {"type": "string"}
    exposure["required"].append("operation_id")
    fields = dict(
        axis={"enum": list(XY)},
        source={"enum": ["fixture", "hardware"]},
        travel_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"},
        target_mm=distance,
        tolerance_mm=distance,
        pulses={**integer, "minimum": -8, "maximum": 8},
        before=exposure,
        after=exposure,
        clutch_epoch=integer,
        encoder_before=integer,
        reached={"type": "boolean"},
        motor_permit={"const": False},
        vm_off_mv={
            "type": "integer",
            "minimum": 0,
            "maximum": 999,
            "x-bhms-unit": "mV",
        },
    )
    required = list(fields)
    fields.update(
        {
            k: {"type": "object"}
            for k in ("motion", "envelope", "rotor_before", "rotor_after")
        }
    )
    return {
        "type": "object",
        "properties": fields,
        "required": required,
        "additionalProperties": False,
    }


def bindings(metrology, profiles, loader, clearance_id):
    stage = metrology["stage"]
    result = {
        "stage_calibration_id": stage["calibration_id"],
        "stage_reader_uid": stage["reader_uid"],
        "stage_mount_id": stage["mount_id"],
        "clearance_id": clearance_id,
        "loader_boot": loader.controller_boot,
        "cassette_id": loader.cassette_id,
        "loader_registration_id": loader.registration_id,
    }
    for a in XY:
        rotor = metrology["rotors"][a]
        for k, v in (
            (
                "commission_sha256",
                hashlib.sha256(canonical(asdict(profiles[a]))).hexdigest(),
            ),
            ("uid", profiles[a].uid),
            ("boot", profiles[a].boot),
            ("head_uid", rotor["head_uid"]),
            ("rotor_calibration_digest", rotor["calibration_digest"]),
        ):
            result[a + "_" + k] = v
    return result


class StageNavigation:
    def __init__(
        self, config, profiles, loader, state_dir, *, simulated, base=Path(".")
    ):
        from triAct.stage_datum.travel import load_receipt

        self.profiles = {p.axis: p for p in profiles}
        if loader is None or any(
            a not in self.profiles or self.profiles[a].clutch_epoch is None for a in XY
        ):
            raise ValueError(
                "Stage navigation requires a registered loader and two guarded stage pods."
            )
        self.loader = loader
        self.source = "fixture" if simulated else "hardware"
        self.directory = Path(state_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        cfg = configuration(
            {
                "stage_metrology": config["stage_metrology"],
                "test_fixture": simulated,
                "axes": {
                    a: {"uid": self.profiles[a].uid, "clutch_required": True}
                    for a in XY
                },
            },
            base,
        )
        if set(cfg["rotors"]) != set(XY):
            raise ValueError("Enroll independent motor readers on both stage axes.")
        self.readers = StageReaders(cfg, simulated)
        self.digest = config["travel_sha256"]
        identities = bindings(cfg, self.profiles, loader, config["clearance_id"])
        self.travel = load_receipt(
            config["travel_receipt"],
            identities=identities,
            source=self.source,
            expected_sha256=self.digest,
        )
        if any(
            self.profiles[a].period_ms != self.travel["drive_period_ms"] for a in XY
        ):
            raise ValueError(
                "Both stage pulse periods must match the qualified travel measurements."
            )
        self.lock = asyncio.Lock()

    def parked(self, hub):
        loader = HubLoader(hub, None).command(LoaderOp.READ)
        required = (
            "chain",
            "rack",
            "x_clear",
            "jaw_open",
            "clip_closed",
            "gate_closed",
            "braked",
            "io_healthy",
            "stage_safe",
            "index_valid",
        )
        excluded = (
            "motion",
            "x_stage",
            "x_slot",
            "jaw_grip",
            "gate_open",
            "clip_open",
            "brake_free",
        )
        if (
            loader.status
            or loader.mode
            or loader.action
            or loader.owner
            or loader.aux_permit
            or loader.fault not in (0, 1)
            or f"{loader.boot:016x}" != self.loader.controller_boot
            or not all(on(loader, k) for k in required)
            or any(on(loader, k) for k in excluded)
            or not occupied(loader, "grip", False)
            or not occupied(loader, "stage", on(loader, "stage_glass"))
            or not 1 <= selected(loader) <= 6
        ):
            raise ValueError(
                "The registered loader, closed clip or focus park is outside the qualified travel configuration."
            )
        return (
            loader.boot,
            loader.custody_epoch,
            loader.sensors,
            loader.slot,
            loader.fault,
        )

    def station(self, axis, *, active=0):
        hub = axis.port.hub
        h = hub.info()
        if h.stage_recovery_revision != 1:
            raise ValueError(
                "The carrier lacks the registered stage recovery firmware."
            )
        if h.active != active or h.inputs & 0x7F != 0x7F:
            raise ValueError("The carrier supply or one of its interlocks changed.")
        loader = self.parked(hub)
        peer = next(a for a in XY if a != axis.profile.axis)
        raw = hub.port(int(peer[-2:])).exchange(
            Request(Op.READ, sequence=secrets.randbits(32), a=82)
        )
        p = self.profiles[peer]
        if (
            raw.uid != p.uid
            or raw.boot != p.boot
            or raw.invalid_edges != p.invalid_edges
            or raw.clutch_state != "engaged"
            or not 0 <= raw.clutch_epoch < 0x7FFFFFFF
            or raw.permit
            or raw.vm_mv >= 1000
            or not (
                raw.mode == Mode.IDLE
                and not raw.fault
                or raw.mode == Mode.TRIPPED
                and raw.fault == MANUAL_FAULT
            )
        ):
            raise ValueError(
                "The other stage axis is outside the registered stationary condition."
            )
        return Station(
            h.generation,
            (
                loader,
                (
                    raw.uid,
                    raw.boot,
                    raw.owner,
                    raw.sequence,
                    raw.encoder,
                    raw.clutch_epoch,
                ),
            ),
        )

    def check_firmware(self, axis):
        if axis.port.hub.info().stage_recovery_revision != 1:
            raise ValueError(
                "Install the stage recovery carrier image before powered navigation."
            )
        for a in XY:
            p = self.profiles[a]
            r = axis.port.hub.port(int(a[-2:])).exchange(
                Request(Op.READ, sequence=secrets.randbits(32), a=84)
            )
            if (r.uid, r.boot, r.stage_recovery_revision, r.probe_engage_ms) != (
                p.uid,
                p.boot,
                1,
                200,
            ):
                raise ValueError(
                    f"{a} lacks the registered guarded probe and winding-engagement deadline."
                )

    async def carriage(self, stack):
        ref = self.readers.cfg["stage"]
        s = await self.readers.sample(stack, ref, "stage-datum", "measure")
        await asyncio.to_thread(retain_stage_archive, self.directory, ref["samples"], s)
        return s

    async def angle(self, stack, axis):
        ref = self.readers.cfg["rotors"][axis]
        return await self.readers.sample(
            stack, ref, "rotor-phase", "observe_rotor_phase"
        )

    async def idle(self, axis, generation):
        r = await axis.clutch_sample(generation)
        if (
            r.permit
            or r.vm_mv >= 1000
            or r.invalid_edges != axis.profile.invalid_edges
            or r.clutch_state != "engaged"
            or r.clutch_epoch is None
            or not 0 <= r.clutch_epoch < 0x7FFFFFFF
            or not (
                r.mode == Mode.IDLE
                and not r.fault
                or r.mode == Mode.TRIPPED
                and r.fault == MANUAL_FAULT
            )
        ):
            raise ValueError(
                "The selected clutch, encoder, fault or motor supply prevents an externally referenced jog."
            )
        return r

    @staticmethod
    def spindle(r):
        return (
            r.uid,
            r.boot,
            r.owner,
            r.sequence,
            r.encoder,
            r.invalid_edges,
            r.clutch_epoch,
            r.mode,
            r.fault,
        )

    def plan(self, axis, stage, target, tolerance):
        from triAct.stage_datum.travel import step_envelope

        key = coordinate(axis)
        other = "y" if key == "x" else "x"
        limits = self.travel["limits_mm"]
        u = stage["uncertainty_mm"] + self.travel["settled_drift_mm"]
        if (
            not all(
                type(v) in (float, int) and math.isfinite(v)
                for v in (target, tolerance, u)
            )
            or u <= 0
            or not u < tolerance
            or not limits[key][0] <= target <= limits[key][1]
        ):
            raise ValueError(
                "Target must be in qualified travel and tolerance must exceed the camera uncertainty."
            )
        for k in (key, other):
            if not limits[k][0] + u <= stage[k + "_mm"] <= limits[k][1] - u:
                raise ValueError(
                    "The present carriage uncertainty overlaps a travel limit."
                )
        delta = target - stage[key + "_mm"]
        if abs(delta) + u <= tolerance:
            return 0, None
        direction = 1 if delta > 0 else -1
        for count in range(
            min(8, self.travel["max_pulses"], self.profiles[axis].max_move), 0, -1
        ):
            e = step_envelope(self.travel, key, direction, count)
            # The whole energized and released path must fit on both axes. Coast
            # and bridge alignment can act against the requested direction.
            lo = min(0, e["final_min_along_mm"], e["min_along_mm"]) * direction
            hi = max(0, e["final_max_along_mm"], e["max_along_mm"]) * direction
            x = stage[key + "_mm"]
            y = stage[other + "_mm"]
            cross = max(e["max_cross_mm"], e["final_max_cross_mm"])
            if (
                limits[key][0] <= x + min(lo, hi) - u
                and x + max(lo, hi) + u <= limits[key][1]
                and limits[other][0] <= y - cross - u
                and y + cross + u <= limits[other][1]
                and max(0, e["final_max_along_mm"]) + u <= abs(delta) + tolerance
            ):
                return count * direction * self.travel["motor_sign"][key], e
        raise ValueError(
            "Every possible first train crosses the fitted travel or target interval."
        )

    def freshness(self, stage, rotor=None):
        now = time.monotonic_ns()
        if now - stage["started_monotonic_ns"] > self.travel[
            "max_observation_age_ms"
        ] * 1_000_000 or (
            rotor is not None and now > rotor["valid_until_monotonic_ns"]
        ):
            raise ValueError("The current carriage photographs or motor phase expired.")

    def verify_path(self, a, pulses, envelope, before, after):
        key = coordinate(a)
        other = "y" if key == "x" else "x"
        sign = (1 if pulses > 0 else -1) * self.travel["motor_sign"][key]
        along = (after[key + "_mm"] - before[key + "_mm"]) * sign
        cross = abs(after[other + "_mm"] - before[other + "_mm"])
        u = (
            before["uncertainty_mm"]
            + after["uncertainty_mm"]
            + self.travel["settled_drift_mm"]
        )
        if (
            not envelope["final_min_along_mm"] - u
            <= along
            <= envelope["final_max_along_mm"] + u
            or cross > envelope["final_max_cross_mm"] + u
        ):
            raise ValueError(
                "Independent X/Y photographs are inconsistent with the qualified motion envelope."
            )
        margin = after["uncertainty_mm"] + self.travel["settled_drift_mm"]
        for k in ("x", "y"):
            if (
                not self.travel["limits_mm"][k][0] + margin
                <= after[k + "_mm"]
                <= self.travel["limits_mm"][k][1] - margin
            ):
                raise ValueError(
                    "Final carriage uncertainty overlaps the qualified boundary."
                )

    async def goto(self, axis, ctx, target, tolerance):
        async with self.lock, axis.move_lock, AsyncExitStack() as stack:
            gen = axis.generation

            def live():
                if (
                    ctx.cancelled.is_set()
                    or not axis.lease_live(ctx)
                    or gen != axis.generation
                ):
                    raise Canceled(detail="The stage positioning lease ended.")

            live()
            a = axis.profile.axis
            try:
                await asyncio.to_thread(self.check_firmware, axis)
                baseline = await asyncio.to_thread(self.station, axis)
                first = await self.idle(axis, gen)
                before = await self.carriage(stack)
                pulses, envelope = self.plan(a, before, target, tolerance)
                rotor = await self.angle(stack, a) if pulses else None
                settled = await self.idle(axis, gen)
                if baseline != await asyncio.to_thread(
                    self.station, axis
                ) or self.spindle(first) != self.spindle(settled):
                    raise ValueError(
                        "Carriage, loader, clutch or supply ownership changed during acquisition."
                    )
                self.freshness(before, rotor)
                live()
            except (ValueError, OSError, RuntimeError) as e:
                raise DeviceFault(
                    str(e),
                    effect="none",
                    proof="Station checked before any power request.",
                ) from e
            result = dict(
                axis=a,
                travel_sha256=self.digest,
                target_mm=target,
                tolerance_mm=tolerance,
                before=before,
                pulses=pulses,
                source=self.source,
                encoder_before=first.encoder,
                clutch_epoch=first.clutch_epoch,
            )
            if not pulses:
                return {
                    **result,
                    "after": before,
                    "reached": True,
                    "motor_permit": False,
                    "vm_off_mv": first.vm_mv,
                }

            # A conventional bound is meaningful only while its original datum survives.
            conventional = (
                axis.valid
                and first.mode == Mode.IDLE
                and first.owner == axis.owner
                and first.encoder == axis.encoder
                and first.clutch_epoch == axis.profile.clutch_epoch
            )
            if conventional:
                expected = (
                    axis.profile.phase_index + axis.position - axis.profile.position
                ) % 32
                if rotor["phase_index"] != expected:
                    axis.valid = False
                    raise DeviceFault(
                        "The independent rotor disagreed with the retained electrical reference.",
                        effect="none",
                        proof="Compared before power request.",
                    )
            else:
                axis.valid = False
            try:
                if conventional:

                    async def check_before_train():
                        if (
                            await asyncio.to_thread(
                                self.station, axis, active=int(a[-2:])
                            )
                        ).surroundings != baseline.surroundings:
                            raise ValueError(
                                "Stationary controls changed before the motor train."
                            )
                        self.freshness(before, rotor)

                    motion = await axis._move(
                        ctx,
                        pulses,
                        abs(pulses) < 5,
                        expected_generation=baseline.generation,
                        before_train=check_before_train,
                    )
                    motion = {
                        **motion,
                        "owner": axis.owner,
                        "mode": "retained reference",
                    }
                else:
                    motion = await self.probe(
                        axis,
                        ctx,
                        gen,
                        live,
                        first,
                        baseline,
                        before,
                        rotor,
                        pulses,
                        stack,
                    )
                live()
                off = await self.idle(axis, gen)
                await asyncio.sleep(envelope["settle_ms"] / 1000)
                current = await asyncio.to_thread(self.station, axis)
                released_generation = (baseline.generation + 1) % (1 << 64) or 1
                if (
                    current.generation != released_generation
                    or current.surroundings != baseline.surroundings
                ):
                    raise ValueError(
                        "Loader or orthogonal stage changed while driving."
                    )
                after = await self.carriage(stack)
                final_rotor = await self.angle(stack, a)
                final = await self.idle(axis, gen)
                live()
                if (
                    current != await asyncio.to_thread(self.station, axis)
                    or self.spindle(off) != self.spindle(final)
                    or final.mode != Mode.IDLE
                    or final.clutch_epoch != first.clutch_epoch
                    or final.owner != motion["owner"]
                    or final.encoder != motion["encoder_edges"]
                    or final_rotor["mechanical_bin"]
                    != (rotor["mechanical_bin"] + pulses) % 160
                ):
                    raise ValueError(
                        "The independent loaded motion, rotor or release did not match the single pulse train."
                    )
                self.freshness(after, final_rotor)
                self.verify_path(a, pulses, envelope, before, after)
                key = coordinate(a)
                return {
                    **result,
                    "after": after,
                    "rotor_before": rotor,
                    "rotor_after": final_rotor,
                    "envelope": envelope,
                    "motion": motion,
                    "reached": abs(after[key + "_mm"] - target)
                    + after["uncertainty_mm"]
                    + self.travel["settled_drift_mm"]
                    <= tolerance,
                    "motor_permit": False,
                    "vm_off_mv": final.vm_mv,
                }
            except BaseException as exc:
                axis.valid = False
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise DeviceLost(
                    f"Stage train outcome needs fresh carriage and rotor readings: {exc}"
                ) from exc

    async def probe(
        self, axis, ctx, gen, live, first, baseline, stage, rotor, pulses, stack
    ):
        p = axis.profile

        async def tx(op, seq, owner, *args):
            live()
            r = await axis.transaction(
                axis.port.exchange,
                Request(op, p.boot, owner, seq, *args),
                generation=gen,
            )
            axis.identity(r)
            return r

        try:
            await axis.transaction(
                axis.port.start_supply,
                p,
                first.owner,
                first.encoder,
                expected_generation=baseline.generation,
                manual_recovery=first.fault == MANUAL_FAULT,
                generation=gen,
            )
            s = await axis.clutch_sample(gen)
            if self.spindle(s) != self.spindle(first) or s.vm_mv < 9300 or s.permit:
                raise ValueError(
                    "Pod reference changed while the isolated motor supply came up."
                )
            if s.fault == MANUAL_FAULT:
                invalid = (
                    s.invalid_edges
                    if s.invalid_edges < 2**31
                    else s.invalid_edges - 2**32
                )
                cleared = await tx(
                    Op.RECOVER_MANUAL,
                    s.sequence + 1,
                    s.owner,
                    invalid,
                    -s.clutch_epoch - 1,
                    s.encoder,
                )
                if (
                    cleared.mode != Mode.IDLE
                    or cleared.permit
                    or cleared.fault
                    or cleared.phase_known is not False
                ):
                    raise ValueError(
                        "Guarded manual fault did not clear to an inhibited idle state."
                    )
            claim = await tx(
                Op.CLAIM,
                secrets.randbelow(0xFFFFFFFF) + 1,
                first.owner,
                1300,
                -1 - first.clutch_epoch,
                first.encoder,
            )
            axis.owner = claim.owner
            if (
                claim.mode != Mode.CLAIMED
                or claim.sequence != 0
                or claim.permit
                or claim.encoder != first.encoder
            ):
                raise ValueError("The stage pod did not accept the guarded claim.")
            # Sample after the acknowledgment to tie the external reading to
            # the firmware's claim-to-engagement deadline.
            at_claim = await self.angle(stack, p.axis)
            if (
                at_claim["mechanical_bin"] != rotor["mechanical_bin"]
                or at_claim["phase_index"] != rotor["phase_index"]
            ):
                raise ValueError(
                    "Applying the inhibited motor supply shifted the registered rotor phase."
                )
            if (
                await asyncio.to_thread(self.station, axis, active=int(p.axis[-2:]))
            ).surroundings != baseline.surroundings:
                raise ValueError(
                    "The parked loader or other stage axis changed before the first pulse."
                )
            self.freshness(stage, at_claim)
            code = probe_reference_code(
                rotor["phase_index"], p.upstream_backlash_pulses, p.encoder_sign
            )
            receipt = await tx(
                Op.PROBE_REFERENCE, 1, claim.owner, pulses, p.period_ms, code
            )
            if (
                receipt.mode != Mode.WAKING
                or receipt.move_sequence != 1
                or receipt.phase_known is not False
            ):
                raise ValueError(
                    "Pod did not acknowledge the measured-phase bounded probe."
                )
            await ctx.running(
                "One bounded train is in progress under the measured rotor phase."
            )
            while True:
                await asyncio.sleep(0.01)
                live()
                s = await axis.sample(gen)
                if (
                    s.fault
                    or s.owner != claim.owner
                    or s.sequence != 1
                    or s.move_sequence != 1
                    or not s.permit
                ):
                    raise ValueError("Stage pod lost its bounded train or its permit.")
                if (
                    await asyncio.to_thread(self.station, axis, active=int(p.axis[-2:]))
                ).surroundings != baseline.surroundings:
                    raise ValueError(
                        "Parked loader or stationary axis changed during the train."
                    )
                if s.mode == Mode.HOLD and s.remaining == 0:
                    break
                if s.mode not in (Mode.WAKING, Mode.MOVING, Mode.SETTLING):
                    raise ValueError("Unexpected moving mode.")
            check = await axis.transaction(
                axis.port.exchange,
                Request(Op.READ, sequence=secrets.randbits(32), a=83),
                generation=gen,
            )
            near = max(0, abs(pulses) - p.upstream_backlash_pulses) * (
                1 if pulses > 0 else -1
            )
            bounds = sorted((pulses, near))
            edges = (s.encoder - first.encoder) * p.encoder_sign
            if (
                check.mode != Mode.HOLD
                or check.owner != claim.owner
                or check.boot != p.boot
                or check.uid != p.uid
                or check.encoder != s.encoder
                or check.position != pulses
                or check.phase_known is not False
                or check.phase_index != (rotor["phase_index"] + pulses) % 32
                or [check.probe_spindle_lower, check.probe_spindle_upper] != bounds
                or not bounds[0] * 17 - 75 <= edges * 75 <= bounds[1] * 17 + 75
            ):
                raise ValueError(
                    "The actual spindle reading does not fit the firmware's bounded backlash interval."
                )
            released = await tx(Op.RELEASE, 2, claim.owner)
            if (
                released.mode != Mode.IDLE
                or released.permit
                or released.encoder != s.encoder
                or released.phase_known is not False
            ):
                raise ValueError("The pod failed to release the qualified train.")
            return {
                "owner": claim.owner,
                "encoder_edges": s.encoder,
                "spindle_interval_pulses": bounds,
                "electrical_phase_after": check.phase_index,
                "mode": "measured-phase jog",
                "manual_fault_cleared": first.fault == MANUAL_FAULT,
                "rotor_at_claim": at_claim,
            }
        finally:
            # Withdraw only our own grant. A timeout or cancellation never retransmits a train.
            if axis.port.window is not None:
                try:
                    await axis.hold_off(owner_only=True)
                finally:
                    off = await axis.transaction(axis.port.power_off)
                    if off is None or off >= 1000:
                        raise DeviceLost(
                            "Could not establish a released stage motor supply."
                        )
