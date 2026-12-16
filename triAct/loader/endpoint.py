"""Installed loader over one shared HubConnection, with registered material custody."""

import asyncio
from contextlib import suppress
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path

from bhms import Array, Canceled, DeviceFault, DeviceServer, OneOf, Range
from .client import HubLoader, Op


DEVICE = "triact-loader"
LEASE_MS = 1800
LIMIT_SECONDS = 125
COUNT = Range(0, None, integer=True, unit="1")
SHELF = Range(1, 6, integer=True, unit="1")
SENSOR = (
    "motion chain rack x_clear x_stage x_slot y_stage y_slot index_valid index_1 "
    "index_2 index_4 jaw_open jaw_grip grip_glass stage_glass slot_glass clip_open "
    "clip_closed gate_open gate_closed braked io_healthy single stage_safe key "
    "stage_empty slot_empty grip_empty brake_free split_supply condenser_supply"
).split()


def on(state, name):
    return bool(state.sensors & (1 << SENSOR.index(name)))


def selected(state):
    return 1 + ((state.sensors >> 9) & 7) if on(state, "index_valid") else 0


def occupied(state, place, present):
    return (
        on(state, f"{place}_glass") == present
        and on(state, f"{place}_empty") != present
    )


@dataclass(frozen=True)
class LoaderCommission:
    cassette_id: str
    registration_id: str
    controller_boot: str
    slots: tuple
    stage: str = ""
    pickup_revision: int = 0

    def __post_init__(self):
        if type(self.pickup_revision) is not int or self.pickup_revision not in (0, 1):
            raise ValueError("Unknown cassette pickup mechanism revision")
        if not isinstance(self.slots, (list, tuple)) or len(self.slots) != 6:
            raise ValueError("Supply six physical slot identities, in order")
        object.__setattr__(self, "slots", tuple(self.slots))
        names = [self.cassette_id, self.registration_id, *self.slots]
        if any(type(x) is not str or len(x) > 128 or x.strip() != x for x in names):
            raise ValueError("Use plain registered labels with at most 128 characters")
        labels = [s for s in self.slots if s]
        if (
            not self.cassette_id
            or not self.registration_id
            or not labels
            or self.stage
            or len(labels) != len(set(labels))
            or not isinstance(self.controller_boot, str)
            or not re.fullmatch(r"[0-9a-f]{16}", self.controller_boot)
            or int(self.controller_boot, 16) == 0
        ):
            raise ValueError(
                "Require a witnessed initially empty stage, unique labels and a nonzero 16-hex-digit boot"
            )


def idle_agrees(state, slots, stage):
    shelf = selected(state)
    return (
        not state.mode
        and not state.action
        and not state.owner
        and all(
            on(state, n)
            for n in (
                "rack",
                "x_clear",
                "jaw_open",
                "clip_closed",
                "gate_closed",
                "braked",
                "io_healthy",
            )
        )
        and not any(
            on(state, n)
            for n in (
                "jaw_grip",
                "x_stage",
                "x_slot",
                "brake_free",
                "gate_open",
                "clip_open",
            )
        )
        and occupied(state, "grip", False)
        and occupied(state, "stage", bool(stage))
        and 1 <= shelf <= 6
        and occupied(state, "slot", bool(slots[shelf - 1]))
    )


class InstalledLoader:
    read_op = Op.READ

    def __init__(self, hub, profile, directory, simulated=False, dock=None):
        if profile.pickup_revision and not simulated:
            raise ValueError("Retained cassette handoff requires physical qualification before enrollment")
        self.dock = dock
        self.hub, self.profile = hub, profile
        self.evidence = "simulated" if simulated else "controller-reported sensors"
        self.port = hub.port(9)
        self.passive = HubLoader(hub, None)
        self.epoch = 0
        self.busy = False
        self.tx = asyncio.Lock()
        self.lease_live = None
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lockfile = (directory / "custody.lock").open("a")
        try:
            fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.lockfile.close()
            raise
        self.db = sqlite3.connect(directory / "custody.sqlite3")
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS custody (singleton INTEGER PRIMARY KEY CHECK(singleton=1), profile TEXT, state TEXT)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS transfers (op TEXT PRIMARY KEY, receipt TEXT)"
            )
            registration = asdict(profile)
            if not profile.pickup_revision:
                del registration["pickup_revision"]  # Preserve the original commissioning token.
            token = hashlib.sha256(
                json.dumps(registration, sort_keys=True).encode()
            ).hexdigest()
            row = self.db.execute(
                "SELECT profile,state FROM custody WHERE singleton=1"
            ).fetchone()
            if row:
                if row[0] != token:
                    raise ValueError(
                        "Cassette commissioning profile differs from this custody journal"
                    )
                self.ledger = json.loads(row[1])
                if "custody_epoch" not in self.ledger:
                    raise ValueError(
                        "Custody journal predates continuity monitoring; inspect and register the cassette anew"
                    )
            else:
                observed = self.passive.command(Op.READ)
                if (
                    f"{observed.boot:016x}" != profile.controller_boot
                    or observed.pickup_revision != profile.pickup_revision
                    or not idle_agrees(observed, profile.slots, profile.stage)
                    or not observed.motor_supplies_off
                ):
                    raise ValueError(
                        "Initial boot, pickup mechanism, rail-off, grip, selected shelf or stage witness disagrees with the physical registration"
                    )
                self.ledger = dict(
                    revision=0,
                    custody_epoch=observed.custody_epoch,
                    slots=list(profile.slots),
                    stage="",
                    uncertain=False,
                    pending=None,
                    reason="",
                )
                with self.db:
                    self.db.execute(
                        "INSERT INTO custody VALUES(1,?,?)",
                        (token, json.dumps(self.ledger)),
                    )
        except BaseException:
            self.close()
            raise

    def close(self):
        self.db.close()
        self.lockfile.close()

    def update(self, entry, receipt=None):
        # One transaction commits both a terminal receipt and the new custody state.
        with self.db:
            if receipt:
                self.db.execute(
                    "INSERT INTO transfers VALUES(?,?)",
                    (receipt["operation"], json.dumps(receipt)),
                )
            self.db.execute(
                "UPDATE custody SET state=? WHERE singleton=1", (json.dumps(entry),)
            )
        self.ledger = entry

    def mark_uncertain(self, reason):
        if not self.ledger["uncertain"]:
            self.update(
                dict(
                    self.ledger,
                    uncertain=True,
                    reason=reason,
                    revision=self.ledger["revision"] + 1,
                )
            )

    def inspect(self, state):
        if f"{state.boot:016x}" != self.profile.controller_boot:
            self.mark_uncertain("Loader boot changed")
        elif state.pickup_revision != self.profile.pickup_revision:
            self.mark_uncertain("Cassette pickup mechanism differs from its registration")
        elif state.custody_epoch != self.ledger["custody_epoch"]:
            self.mark_uncertain(
                "Loader captured a change of parked custody or local chain"
            )
        elif not self.busy and not idle_agrees(
            state, self.ledger["slots"], self.ledger["stage"]
        ):
            self.mark_uncertain(
                "Park, confirmed empty/present or selected shelf no longer agrees with journal"
            )

    async def wire(self, fn, *args, epoch=None, **kwargs):
        async with self.tx:
            if epoch is not None and epoch != self.epoch:
                raise Canceled(
                    effect="unverified",
                    detail="Independent loader stop fenced the command",
                )
            work = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
            try:
                return await asyncio.shield(work)
            except asyncio.CancelledError:
                with suppress(Exception):
                    await asyncio.shield(work)
                raise

    async def inventory(self):
        state = await self.wire(self.passive.command, Op.READ)
        self.inspect(state)
        ledger = self.ledger
        return dict(
            cassette_id=self.profile.cassette_id,
            registration_id=self.profile.registration_id,
            revision=ledger["revision"],
            registered_slots=list(self.profile.slots),
            slots=list(ledger["slots"]),
            stage=ledger["stage"],
            uncertain=ledger["uncertain"],
            reason=ledger["reason"],
            controller_boot=f"{state.boot:016x}",
            pickup_revision=state.pickup_revision,
            sensors=state.sensors,
            power=dict(topology="separate" if state.split_supply else "shared",
                       glass_supply_ok=state.glass_supply_ok,
                       condenser_supply_ok=state.condenser_supply_ok,
                       condenser_permit=state.aux_permit),
            phase=state.phase,
            action=state.action,
            custody_epoch=state.custody_epoch,
            claim_ready=state.claim_ready,
            sensor_evidence=self.evidence,
            identity_evidence="operator registration and custody journal",
        )

    async def stop(self):
        self.epoch += 1
        # DROP only the EXT generation taken by this facade. The passive TL STOP
        # leaves independently owned pod and other port grants alone.
        try:
            await self.wire(self.port.withdraw)
        finally:
            await self.wire(self.passive.command, Op.STOP)

    def take_ext(self):
        # Other axis facades share the same HubConnection. Inspect and TAKE as
        # one transaction so this port cannot withdraw another AX09 grant.
        with self.hub.lock:
            state = self.hub.info()
            if state.active:
                raise DeviceFault("Another hub output owns motion power", effect="none")
            if self.dock:
                self.port.power_on(state.generation, stage_exchange=True)
            else:
                self.port.power_on(state.generation)

    async def transfer(
        self, ctx, direction, slide_id, slot, expected_revision, dock_sha256=""
    ):
        if self.dock is None:
            if dock_sha256:
                raise DeviceFault(
                    "The requested XY dock is missing on this loader.", effect="none"
                )
            return await self._transfer(
                ctx, direction, slide_id, slot, expected_revision
            )
        if not self.dock.pin or self.dock.pin != dock_sha256:
            raise DeviceFault(
                "Unqualified or substituted stage XY dock receipt.", effect="none"
            )
        async with self.dock.lock:
            with self.hub.lock:
                if self.hub.info().active:
                    raise DeviceFault(
                        "An axis owns the supply before XY docking.", effect="none"
                    )
                self.hub.stage_dock_reserved = True
            try:
                return await self._transfer(
                    ctx, direction, slide_id, slot, expected_revision
                )
            finally:
                with self.hub.lock:
                    self.hub.stage_dock_reserved = False

    async def _transfer(self, ctx, direction, slide_id, slot, expected_revision):
        if self.busy:
            raise DeviceFault("Loader operation in progress", effect="none")
        self.busy = True
        epoch = self.epoch
        issued = claimed = attempted = False
        try:
            ledger = self.ledger
            loading = direction == "load"
            if (
                direction not in ("load", "return")
                or type(slot) is not int
                or not 1 <= slot <= 6
                or not slide_id
                or slide_id != self.profile.slots[slot - 1]
                or ledger["uncertain"]
                or ledger["revision"] != expected_revision
                or (ledger["slots"][slot - 1], ledger["stage"])
                != ((slide_id, "") if loading else ("", slide_id))
            ):
                raise DeviceFault(
                    "Registered identity, revision, stage or source custody disagrees",
                    effect="none",
                )
            initial = await self.wire(self.passive.command, Op.READ, epoch=epoch)
            if (
                f"{initial.boot:016x}" != self.profile.controller_boot
                or initial.pickup_revision != self.profile.pickup_revision
                or initial.custody_epoch != ledger["custody_epoch"]
                or not idle_agrees(initial, ledger["slots"], ledger["stage"])
            ):
                self.mark_uncertain(
                    "Boot or confirmed idle station disagrees before transfer"
                )
                raise DeviceFault(
                    "Inspect loader custody and commission again", effect="none"
                )
            if not initial.claim_ready:
                raise DeviceFault(
                    "Loader requires its physical reconcile key at the witnessed park",
                    effect="none",
                )
            if not on(initial, "stage_safe"):
                raise DeviceFault("Independent stage-safe input is low", effect="none")
            dock_proof = []
            if self.dock:
                first, before_dock, held_dock = await self.dock.activate(
                    self, initial, epoch, ctx
                )
                dock_proof = [before_dock, held_dock]
                self.dock.fresh(held_dock)
            attempted = True
            await self.wire(self.take_ext, epoch=epoch)
            link = HubLoader(self.hub, self.port.window)
            owner = secrets.randbits(32) or 1

            async def send(op, seq, arg=0):
                r = await self.wire(
                    link.command,
                    op,
                    boot=initial.boot,
                    owner=owner,
                    sequence=seq,
                    argument=arg,
                    epoch=epoch,
                )
                if r.status or r.boot != initial.boot or r.pickup_revision != initial.pickup_revision:
                    raise DeviceFault(
                        f"Local loader refused {op.name} (status {r.status}); inspect key, park and permits",
                        effect="unverified" if issued else "none",
                    )
                return r

            # Let the real motion comparator settle, within the hub's 850 ms grant.
            deadline = time.monotonic() + 0.35
            while True:
                sample = await self.wire(link.command, Op.READ, epoch=epoch)
                if sample.glass_power_ready:
                    break
                if time.monotonic() >= deadline:
                    raise DeviceFault(
                        "Motion supervisor or local latch remained low", effect="none"
                    )
                await asyncio.sleep(0.008)
            claim = await send(Op.CLAIM, 1, LEASE_MS)
            claimed = True
            if claim.custody_epoch != initial.custody_epoch:
                self.mark_uncertain("Custody witness changed during loader acquisition")
                raise DeviceFault(
                    "Inspect the cassette after its continuity change", effect="none"
                )
            if not claim.reconciled or claim.owner != owner or claim.sequence != 1:
                raise DeviceFault(
                    "Physical key or loader claim was not acknowledged", effect="none"
                )
            self.authority(ctx, epoch)
            if self.dock:
                await self.dock.check(self, initial, epoch, first)
                self.dock.fresh(held_dock)
            self.update(
                dict(
                    ledger,
                    uncertain=True,
                    revision=ledger["revision"] + 1,
                    pending=ctx.operation_id,
                    reason="Transfer issued; terminal custody awaiting confirmation",
                )
            )
            issued = True
            cmd = await send(Op.LOAD_STAGE if loading else Op.RETURN_SLOT, 2, slot)
            seq = 2
            renew = time.monotonic() + 0.18
            deadline = time.monotonic() + LIMIT_SECONDS
            phases = []
            if cmd.owner != owner or cmd.command != seq or cmd.slot != slot:
                raise RuntimeError(
                    "Native command acceptance did not match owner, slot and sequence"
                )
            while True:
                self.authority(ctx, epoch)
                now = time.monotonic()
                if now >= deadline:
                    raise RuntimeError("Transfer exceeded bounded phase budget")
                if now >= renew:
                    seq += 1
                    rd = await send(Op.RENEW, seq, LEASE_MS)
                    renew = now + 0.18
                else:
                    rd = await self.wire(link.command, Op.READ, epoch=epoch)
                if (
                    rd.fault
                    or rd.boot != initial.boot
                    or rd.pickup_revision != initial.pickup_revision
                    or rd.owner != owner
                    or rd.command != 2
                    or rd.sequence != seq
                    or rd.slot != slot
                ):
                    raise RuntimeError(
                        "Loader boot, command, ownership or fault changed"
                    )
                if self.dock:
                    self.dock.check_state(rd, 3)
                    await self.dock.check(self, initial, epoch, first)
                if not phases or phases[-1]["phase"] != rd.phase:
                    phases.append(
                        dict(
                            phase=rd.phase,
                            action=rd.action,
                            sensors=rd.sensors,
                            command_sequence=rd.command,
                        )
                    )
                if rd.landed and not rd.mode:
                    if (
                        rd.action
                        or selected(rd) != slot
                        or not occupied(rd, "stage", loading)
                        or not occupied(rd, "slot", not loading)
                        or not occupied(rd, "grip", False)
                        or not all(
                            on(rd, n)
                            for n in (
                                "x_clear",
                                "jaw_open",
                                "clip_closed",
                                "gate_closed",
                                "braked",
                                "rack",
                                "io_healthy",
                                "stage_safe",
                            )
                        )
                    ):
                        raise RuntimeError(
                            "Independent terminal sensor checks disagreed with reported landing"
                        )
                    break
                await asyncio.sleep(0.012)
            released = await send(Op.RELEASE, seq + 1)
            if released.owner or released.mode or released.action:
                raise RuntimeError("Local controller did not release outputs")
            claimed = False
            await self.wire(self.port.withdraw, epoch=epoch)
            deadline = time.monotonic() + 0.45
            while True:
                post = await self.wire(self.passive.command, Op.READ, epoch=epoch)
                if post.motor_supplies_off:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("EXT motion supervisor remained on after DROP")
                await asyncio.sleep(0.008)
            slots = list(ledger["slots"])
            slots[slot - 1] = "" if loading else slide_id
            stage = slide_id if loading else ""
            if (
                post.boot != initial.boot
                or post.pickup_revision != initial.pickup_revision
                or post.custody_epoch != initial.custody_epoch
                or not post.claim_ready
                or post.fault
                or selected(post) != slot
                or not idle_agrees(post, slots, stage)
            ):
                raise RuntimeError(
                    "Rail-off landing check disagreed with the two stations"
                )
            self.authority(ctx, epoch)
            if self.dock:
                dock_proof.append(await self.dock.finish(self, initial, epoch, first, slots, stage))
            receipt = dict(
                dock_sha256=self.dock.pin if self.dock else "",
                dock_samples=[q["sample_sha256"] for q in dock_proof],
                operation=ctx.operation_id,
                slide_id=slide_id,
                slot=slot,
                direction=direction,
                revision=self.ledger["revision"],
                command_sequence=2,
                terminal_sensors=rd.sensors,
                controller_boot=self.profile.controller_boot,
                reported_landed=True,
                rail_off=True,
            )
            self.update(
                dict(
                    self.ledger,
                    uncertain=False,
                    reason="",
                    pending=None,
                    slots=slots,
                    stage=stage,
                ),
                dict(
                    receipt,
                    phase_observations=phases,
                    owner=owner,
                    rail_off_sensors=post.sensors,
                    dock_observations=dock_proof,
                ),
            )
            attempted = False
            return receipt
        except BaseException as exc:
            if claimed:
                with suppress(Exception):
                    await self.stop()
            if isinstance(exc, (Canceled, DeviceFault, asyncio.CancelledError)):
                raise
            raise DeviceFault(
                str(exc),
                effect="unverified"
                if issued
                or (
                    self.dock
                    and self.dock.actuator
                    and self.dock.actuator.read()[0] != 1
                )
                else "none",
            ) from exc
        finally:
            try:
                if attempted:
                    await self.wire(self.port.withdraw)
            finally:
                self.busy = False

    def authority(self, ctx, epoch):
        if epoch != self.epoch or ctx.cancelled.is_set() or not self.lease_live(ctx):
            raise Canceled(
                detail="Loader canceled or BHMS lease lost",
                effect="unverified" if self.ledger["uncertain"] else "none",
            )


def device_server(hub, profile, state_dir, *, simulated=False, dock=None):
    loader = InstalledLoader(hub, profile, state_dir, simulated, dock)
    server = DeviceServer(DEVICE, state_dir=state_dir, durability="full")
    dev = server.device(
        DEVICE,
        resources=[DEVICE],
        capabilities=["triact.loader.cassette"],
        description="Sensor-gated cassette transfer with operator-registered slide identities",
    )

    def lease_live(ctx):
        lease = server.leases.get(ctx.lease_id)
        return bool(
            lease
            and lease.state == "active"
            and lease.fence == ctx.fence
            and lease.principal == ctx.principal
        )

    loader.lease_live = lease_live
    six = Array(str, min_items=6, max_items=6)

    @dev.property(
        schema=dict(
            cassette_id=str,
            registration_id=str,
            revision=COUNT,
            registered_slots=six,
            slots=six,
            stage=str,
            uncertain=bool,
            reason=str,
            controller_boot=str,
            pickup_revision=COUNT,
            sensors=COUNT,
            power=dict(topology=str, glass_supply_ok=bool, condenser_supply_ok=bool,
                       condenser_permit=bool),
            phase=COUNT,
            action=COUNT,
            custody_epoch=COUNT,
            claim_ready=bool,
            sensor_evidence=str,
            identity_evidence=str,
        ),
        validity_ms=50,
        evidence="reported",
    )
    async def inventory():
        """Read TL sensors now and the last journaled identities. Uncertain entries require witnessed re-registration."""
        return await loader.inventory()

    @dev.property(
        schema=dict(
            required=bool,
            qualified=bool,
            source=str,
            receipt_sha256=str,
            target_x_mm=Range(None,None,unit="mm"),
            target_y_mm=Range(None,None,unit="mm"),
            capture_tolerance_mm=Range(0,None,unit="mm"),
        ),
        validity_ms=100,
        evidence="reported",
    )
    async def dock_registration():
        """Read the pinned docking target, source and qualified capture window."""
        from .stage_dock import empty_registration

        return loader.dock.registration() if loader.dock else empty_registration()

    @dev.action(
        effect="hazardous",
        idempotency="relative",
        requires_lease=True,
        cancel="supported",
        on_lease_loss="cancel",
        max_duration_ms=(LIMIT_SECONDS + 3) * 1000,
        completion_evidence="reported",
        verified_by=["inventory"],
        output=dict(
            operation=str,
            dock_sha256=str,
            dock_samples=Array(str, min_items=0, max_items=3),
            slide_id=str,
            slot=SHELF,
            direction=str,
            revision=COUNT,
            command_sequence=COUNT,
            terminal_sensors=COUNT,
            controller_boot=str,
            reported_landed=bool,
            rail_off=bool,
        ),
    )
    async def transfer_slide(
        ctx,
        direction: OneOf("load", "return"),
        slide_id: str,
        slot: SHELF,
        expected_revision: COUNT,
        dock_sha256: str = "",
    ):
        """Transfer a registered slide with local key, stage-safe and custody witnesses, then withdraw EXT power."""
        return await loader.transfer(
            ctx, direction, slide_id, slot, expected_revision, dock_sha256
        )

    @dev.on_stop(evidence="reported", max_duration_ms=1700)
    async def halt(ctx):
        await loader.stop()

    return server, loader
