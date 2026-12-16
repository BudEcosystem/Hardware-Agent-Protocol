"""Positive stage-dock fixture, independent carriage observations and qualification.

The released instrument has no physical XY dock interlock. Only the separately
identified compiled fixture can exercise this interface. A physical profile
cannot turn missing receiver contacts into a transfer permit.
"""

import asyncio
from contextlib import AsyncExitStack
from hashlib import sha256
import math
import os
from pathlib import Path
import secrets
import struct
import time
import tempfile

from triAct.firmware.link import Request, Op, Mode, MANUAL_FAULT
from triAct.stage_datum.reader import canonical

CLEAR, MOVING, HELD, FAULT = 1, 2, 3, 4
REVISION = 0xD1
FIXTURE_ID = "dry-kinematic-exchange-fixture/1"
HERE = Path(__file__).resolve().parent


def digest(value):
    return sha256(canonical(value)).hexdigest()


class FixtureActuator:
    """Exclusive native-fixture interface. The simulator owns the return contacts."""

    def __init__(self, stream):
        self.stream = stream
        os.pwrite(stream.fileno(), bytes(32), 0)

    def request(self, engage):
        os.pwrite(self.stream.fileno(), bytes([int(engage)]), 0)

    def read(self):
        state, contacts, dx, dy = struct.unpack(
            "<BB6xdd", os.pread(self.stream.fileno(), 24, 8)
        )
        return state, contacts, dx, dy

    def xy(self, x, y):
        _, _, dx, dy = self.read()
        return x + dx, y + dy

    def interrupt_receiver(self):
        """Independent failure injection. It cannot be reversed by an agent."""
        os.pwrite(self.stream.fileno(), b"\x01", 1)


def identities(navigation):
    from triAct.firmware.stage_navigation import bindings

    return bindings(
        navigation.readers.cfg,
        navigation.profiles,
        navigation.loader,
        navigation.travel["identities"]["clearance_id"],
    )


def fixture_receipt(navigation):
    """Independently sample an inert accurate locator and its rejecting outer annulus."""
    # These are geometric parameters of a simulated fixture only. The current
    # unmodified native stage and pad contacts have zero symmetric XY allowance.
    from .dock_qualification import load

    gauge = load()
    samples = gauge["records"]
    return dict(
        schema="triact.loader.dock/1",
        source="fixture",
        **({"pickup_revision": navigation.loader.pickup_revision} if getattr(navigation.loader, "pickup_revision", 0) else {}),
        fixture_id=FIXTURE_ID,
        identities=identities(navigation),
        travel_sha256=navigation.digest,
        geometry_sha256=sha256((HERE / "dock_fixture.h").read_bytes()).hexdigest(),
        target_x_mm=0.0,
        target_y_mm=0.0,
        capture_radius_mm=0.43,
        seated_radius_mm=0.04,
        max_observation_age_ms=2000,
        held_out_gauge_records=samples,
        jig_sha256=gauge["jig_sha256"],
        design_limits=gauge["design_limits"],
        design_sha256=gauge["design_sha256"],
    )


def qualify(navigation, receipt, expected):
    if navigation.source != "fixture":
        raise ValueError(
            "Physical cassette exchange requires a qualified independent XY lock, retraction witness and local extension interlock; the released board has none."
        )
    if (
        type(expected) is not str
        or len(expected) != 64
        or digest(receipt) != expected
        or receipt != fixture_receipt(navigation)
    ):
        raise ValueError(
            "The independently registered synthetic dock, exact actuator model, gauge holdouts or stage identities differ."
        )
    rows = receipt["held_out_gauge_records"]
    for a in range(0, 360, 45):
        ray = [
            q
            for q in rows
            if math.dist(
                (q["x_mm"], q["y_mm"]),
                (0.445 * math.cos(math.radians(a)), 0.445 * math.sin(math.radians(a))),
            )
            < 1e-8
        ]
        if (
            len(ray) != 1
            or not ray[0]["locked"]
            or ray[0]["retracted"]
            or math.hypot(*ray[0]["seated_xy_mm"]) + ray[0]["gauge_uncertainty_mm"]
            >= receipt["seated_radius_mm"]
        ):
            raise ValueError(
                "A held-out radial loading trial is missing or outside its seated interval."
            )
    if not all(
        not q["locked"] and q["retracted"]
        for q in rows
        if math.hypot(q["x_mm"], q["y_mm"]) > 0.45
    ):
        raise ValueError("An outside-capture trial gave a false locked witness.")
    return receipt


class Guard:
    def __init__(self, navigation, actuator=None, receipt=None, pinned=None):
        self.nav = navigation
        self.actuator = actuator
        self.receipt = (
            qualify(navigation, receipt, pinned) if receipt is not None else None
        )
        if self.receipt and type(actuator) != FixtureActuator:
            raise ValueError(
                "The qualified fixture needs its independent native actuator contact pair."
            )
        self.pin = pinned if self.receipt else ""
        self.lock = navigation.lock
        if self.receipt:
            folder = navigation.directory / "exchange-dock"
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = folder / (self.pin + ".json")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
                draft = Path(out.name)
                try:
                    out.write(canonical(self.receipt))
                    out.flush()
                    os.fsync(out.fileno())
                    draft.replace(target)
                finally:
                    draft.unlink(missing_ok=True)

    def registration(self):
        return dict(
            required=True,
            qualified=self.receipt is not None,
            source=self.nav.source,
            receipt_sha256=self.pin,
            target_x_mm=self.receipt["target_x_mm"] if self.receipt else 0.0,
            target_y_mm=self.receipt["target_y_mm"] if self.receipt else 0.0,
            capture_tolerance_mm=self.receipt["capture_radius_mm"]
            if self.receipt
            else 0.0,
        )

    def require(self):
        if (
            not self.receipt
            or digest(self.receipt) != self.pin
            or self.receipt["identities"] != identities(self.nav)
        ):
            raise ValueError(
                "Stage XY dock is unqualified: this instrument needs fresh registered carriage metrology and an independently retained positive exchange lock."
            )

    def check_state(self, rd, state):
        real, contacts, _, _ = self.actuator.read()
        if (rd.dock_revision, rd.dock_state, real, contacts) != (
            REVISION,
            state,
            state,
            1 if state == CLEAR else 2,
        ):
            raise ValueError(
                "Independent dock tail / captured receiver contacts are absent, contradictory, stale or in transition."
            )

    def signatures(self, hub):
        out = []
        for axis in ("AX03", "AX04"):
            profile = self.nav.profiles[axis]
            r = hub.port(int(axis[-2:])).exchange(
                Request(Op.READ, sequence=secrets.randbits(32), a=82)
            )
            if (
                (r.uid, r.boot, r.invalid_edges)
                != (profile.uid, profile.boot, profile.invalid_edges)
                or r.clutch_state != "engaged"
                or type(r.clutch_epoch) is not int
                or not 0 <= r.clutch_epoch < 0x7FFFFFFF
                or r.permit
                or r.vm_mv >= 1000
                or not (
                    (r.mode == Mode.IDLE and not r.fault)
                    or (r.mode == Mode.TRIPPED and r.fault == MANUAL_FAULT)
                )
            ):
                raise ValueError(
                    "A stage drive was powered, unavailable, manually released or outside its registered stationary state."
                )
            out.append((r.uid, r.boot, r.owner, r.sequence, r.encoder, r.clutch_epoch))
        return tuple(out)

    async def observe(self):
        async with AsyncExitStack() as stack:
            w = await self.nav.carriage(stack)
        x, y, u = [w[k] for k in ("x_mm", "y_mm", "uncertainty_mm")]
        if not all(math.isfinite(v) for v in (x, y, u)) or u <= 0:
            raise ValueError(
                "Invalid uncertainty on the independent carriage measurement."
            )
        self.fresh(w)
        return w

    def fresh(self, w):
        if (
            not 0
            <= time.monotonic_ns() - w["finished_monotonic_ns"]
            <= self.receipt["max_observation_age_ms"] * 1000000
        ):
            raise ValueError(
                "The bracketed carriage exposure expired before dock actuation."
            )

    async def activate(self, loader, initial, epoch, ctx):
        self.require()
        self.check_state(initial, CLEAR)
        first = await loader.wire(self.signatures, loader.hub, epoch=epoch)
        before = await self.observe()
        radius = self.receipt["capture_radius_mm"]
        target = (self.receipt["target_x_mm"], self.receipt["target_y_mm"])
        if (
            math.dist((before["x_mm"], before["y_mm"]), target)
            + before["uncertainty_mm"]
            > radius
        ):
            raise ValueError(
                "The measured carriage and its uncertainty are outside the registered XY docking capture window. Position the stage first."
            )
        now = await loader.wire(loader.passive.command, loader.read_op, epoch=epoch)
        self.check_state(now, CLEAR)
        from .endpoint import on, idle_agrees

        if (
            (now.boot, now.custody_epoch) != (initial.boot, initial.custody_epoch)
            or not on(now, "stage_safe")
            or not now.claim_ready
            or not idle_agrees(now, loader.ledger["slots"], loader.ledger["stage"])
        ):
            raise ValueError("Park, custody or clip changed during dock measurement.")
        if first != await loader.wire(self.signatures, loader.hub, epoch=epoch):
            raise ValueError(
                "Stage clutch/encoder history changed before dock actuation."
            )
        self.fresh(before)
        loader.authority(ctx, epoch)
        self.actuator.request(True)
        until = time.monotonic() + 0.5
        while time.monotonic() < until:
            rd = await loader.wire(loader.passive.command, loader.read_op, epoch=epoch)
            if rd.dock_state in (HELD, FAULT):
                break
            await asyncio.sleep(0.004)
        self.check_state(rd, HELD)
        after = await self.observe()
        # Coarse optical observations corroborate the position; independently
        # gauged pin/receiver contact supplies the finer seated tolerance.
        if (
            math.dist((after["x_mm"], after["y_mm"]), target)
            > after["uncertainty_mm"] + self.receipt["seated_radius_mm"]
        ):
            raise ValueError(
                "The receiver indicates seated but the independent carriage image disagrees."
            )
        if (
            before["sample_sha256"] == after["sample_sha256"]
            or before["service_epoch"] != after["service_epoch"]
        ):
            raise ValueError(
                "Retained and retracted carriage observations must be fresh and from one camera boot."
            )
        await self.check(loader, initial, epoch, first)
        return first, before, after

    async def check(self, loader, initial, epoch, first):
        from .endpoint import on

        rd = await loader.wire(loader.passive.command, loader.read_op, epoch=epoch)
        self.check_state(rd, HELD)
        if (rd.boot, rd.custody_epoch) != (
            initial.boot,
            initial.custody_epoch,
        ) or not on(rd, "stage_safe"):
            raise ValueError(
                "Focus park, XY retention or cassette custody changed during exchange."
            )
        if await loader.wire(self.signatures, loader.hub, epoch=epoch) != first:
            raise ValueError(
                "A raw stage encoder or hand clutch changed during exchange."
            )

    async def finish(self, loader, initial, epoch, first, slots, stage):
        await self.check(loader, initial, epoch, first)
        after = await self.observe()
        target = (self.receipt["target_x_mm"], self.receipt["target_y_mm"])
        if (
            math.dist((after["x_mm"], after["y_mm"]), target)
            > after["uncertainty_mm"] + self.receipt["seated_radius_mm"]
        ):
            raise ValueError(
                "End-of-transfer independent carriage position disagrees with retained seat."
            )
        await self.check(loader, initial, epoch, first)
        from .endpoint import idle_agrees

        parked = await loader.wire(loader.passive.command, loader.read_op, epoch=epoch)
        if (
            not parked.motor_supplies_off
            or not parked.claim_ready
            or not idle_agrees(parked, slots, stage)
        ):
            raise ValueError(
                "Rail-off, retained occupancy, parked gripper and closed clip must agree before unlocking the carriage."
            )
        self.actuator.request(False)
        deadline = time.monotonic() + 0.5
        while True:
            rd = await loader.wire(loader.passive.command, loader.read_op, epoch=epoch)
            if rd.dock_state == CLEAR or time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.003)
        self.check_state(rd, CLEAR)
        return after


def empty_registration():
    return dict(
        required=False,
        qualified=False,
        source="none",
        receipt_sha256="",
        target_x_mm=0.0,
        target_y_mm=0.0,
        capture_tolerance_mm=0.0,
    )
