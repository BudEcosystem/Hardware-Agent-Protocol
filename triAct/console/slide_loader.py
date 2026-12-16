"""Fixed slot-04 kinematics, material ownership and BHMS endpoint for the simulated cassette."""

from __future__ import annotations

from bisect import bisect_right
import hashlib
import json
from pathlib import Path

import numpy as np
from bhms.server.context import Canceled, DeviceFault
from bhms.server.decorators import Array, OneOf, Range
from simlab.simdevice import TwinHost, make_server, simulated_device

from .micrometer_bench import write_json

LOADER = "loader-1"
GAUGE = "gauge"
STAGE = "microscope_stage"
SLOT = "cassette_slot_04"
GRIP = "loader_gripper"
REVIEW = Path(__file__).resolve().parents[1] / "design/review"
# pose columns: frame, carriage X/Y relative to (0,-32,156), per-jaw opening, cam fraction.
# These are checked against animate_handling() in test_cassette.py.
POSES = [
    (1, 0, 0, 0, 1),
    (7, -10, 0, 0, 1),
    (27, -79, 0, 0, 1),
    (39, -119, 0, 0, 0),
    (55, -174, 0, 0, 0),
    (90, -174, -112, 0, 0),
    (130, -80, -112, 0, 0),
    (138, -80, -112, 2, 0),
    (164, -174, -112, 2, 0),
    (188, -80, -112, 2, 0),
    (196, -80, -112, 0, 0),
    (223, -174, -112, 0, 0),
    (248, -174, 0, 0, 0),
    (261, -113, 0, 0, 0),
    (272, -62, 0, 0, 1),
    (282, -8, 0, 0, 1),
    (292, 0, 0, 0, 1),
    (295, 0, 0, 0, 0),
    (298, 0, 0, 2, 0),
    (312, -12, 0, 2, 0),
]
COMB = [
    (1, 0),
    (80, 0),
    (90, 3.75),
    (145, 3.75),
    (155, 0),
    (166, 0),
    (176, 3.75),
    (222, 3.75),
    (233, 0),
    (312, 0),
]
# The last 20 frames run in reverse to re-grasp the staged glass. Frame 292 and
# frame 1 share the same pose. The outbound segment then follows 2..164.
ROUTE = tuple(range(164, 313)) + tuple(range(311, 291, -1)) + tuple(range(2, 165))
CYCLE = len(ROUTE) - 1
STAGED = ROUTE.index(312)
COLS = np.asarray(POSES).T
GATE = np.asarray(COMB).T
CHECKS = {0, STAGED, CYCLE} | {
    i
    for i, f in enumerate(ROUTE)
    if f
    in (
        7,
        27,
        39,
        55,
        80,
        90,
        130,
        138,
        145,
        155,
        164,
        166,
        176,
        188,
        196,
        222,
        223,
        233,
        248,
        261,
        272,
        282,
        292,
        295,
        298,
    )
}
# mode changes at these four checkpoint indices, each with both sides in position.
PICK = ROUTE.index(196)
SEAT = ROUTE.index(295)
TAKE = ROUTE.index(295, STAGED)
STORE = ROUTE.index(138, TAKE)


def reviewed_model():
    path = json.loads((REVIEW / "slide-path.json").read_text())
    sweep = json.loads((REVIEW / "transfer-clearance.json").read_text())
    if (
        path["sha256"] != sweep["sha256"]
        or path["sha256"]
        != hashlib.sha256((REVIEW / "TriAct.blend").read_bytes()).hexdigest()
        or path["envelope_intrusions"]
        or sweep["intrusions"]
        or path["frames"] != [1, 312]
        or sweep["clip"]["seated_before_release_frame"] != 295
    ):
        raise RuntimeError(
            "Slot 04 clearance evidence does not match the cassette transfer"
        )
    return path["sha256"]


def owner(tick):
    n = tick % CYCLE
    if n < PICK or n >= STORE:
        return SLOT
    if SEAT <= n < TAKE:
        return STAGE
    return GRIP


def pose(tick):
    frame = ROUTE[tick % CYCLE]
    x, y, jaw, cam = [float(np.interp(frame, COLS[0], col)) for col in COLS[1:]]
    # Blender's clamped cubic comb keys have horizontal handles at thirds of each interval.
    i = min(bisect_right(GATE[0], frame) - 1, len(COMB) - 2)
    (f0, h0), (f1, h1) = COMB[i : i + 2]
    t = (frame - f0) / (f1 - f0)
    comb = h0 + (h1 - h0) * t * t * (3 - 2 * t)
    return dict(
        frame=frame,
        x_mm=x,
        y_mm=y - 32,
        z_mm=156.0,
        jaw_open_mm=jaw,
        retainer_deflection_mm=1.4 * cam,
        comb_lift_mm=comb,
    )


def slot(i):
    return f"cassette_slot_{i:02d}"


class Loader:
    def __init__(self, world, scope, path, resume):
        self.world, self.scope, self.path = world, scope, path
        self.design = reviewed_model()
        self.tick = 0
        self.active = False
        self.native = None
        self.slots = [f"blank-{i:02d}" if i != 4 else GAUGE for i in range(1, 7)]
        for i, name in enumerate(self.slots, 1):
            if i != 4:
                world.ledger.add_container(name, "slide", {}, slot(i))
        if resume:
            record = json.loads(Path(resume).read_text())
            self.tick = record["tick"]
            if (
                type(self.tick) is not int
                or self.tick < 0
                or record["design_sha256"] != self.design
                or record["seed"] != self.world.seed
                or record["format"] != 1
            ):
                raise ValueError("Invalid checkpoint, seed or reviewed design")
            world.ledger.move(GAUGE, owner(self.tick), None)
            if record != self.snapshot():
                raise ValueError(
                    "Checkpoint pose and inventory disagree with the verified route"
                )
        self.persist()

    @property
    def clear(self):
        if self.native is not None:
            return self.native.clear
        return not self.active and self.tick % CYCLE in (0, STAGED)

    def snapshot(self):
        if self.native is not None:
            return self.native.snapshot()
        ledger = self.world.ledger

        def at(site):
            ids = ledger.containers_at(site)
            if len(ids) > 1:
                raise ValueError("Conflicting slide identities at " + site)
            return ids[0] if ids else ""

        return dict(
            format=1,
            seed=self.world.seed,
            design_sha256=self.design,
            tick=self.tick,
            **pose(self.tick),
            gauge_owner=ledger.location(GAUGE),
            stage=at(STAGE),
            gripper=at(GRIP),
            slots=[at(slot(i)) for i in range(1, 7)],
        )

    def persist(self):
        write_json(self.path, self.snapshot())

    def check(self, intent, slide, selected, expected):
        n = self.tick % CYCLE
        if slide != GAUGE or selected != 4:
            raise ValueError(
                "Only the registered gauge and reviewed slot 04 have a transfer path"
            )
        if self.tick != expected or intent != ("load" if n < STAGED else "return"):
            raise ValueError(
                "Stale transfer cursor or wrong direction; read transfer_state"
            )
        view = self.snapshot()
        actual_owner = owner(self.tick)
        wanted_slots = self.slots.copy()
        wanted_slots[3] = GAUGE if actual_owner == SLOT else ""
        if (
            view["gauge_owner"] != actual_owner
            or view["slots"] != wanted_slots
            or view["stage"] != (GAUGE if actual_owner == STAGE else "")
            or view["gripper"] != (GAUGE if actual_owner == GRIP else "")
        ):
            raise ValueError("Source identity or destination occupancy interlock")
        if (
            self.scope.optics_moving()
            or self.scope.magnification != 10
            or abs(self.scope.true_z_um() - 20) > 1
            or max(abs(v - 1024) for v in self.scope.true_xy_um()) > 1
        ):
            raise ValueError(
                "Park stage at (1024,1024) µm, focus at 20 µm, and select 10×"
            )

    def commit_frame(self, op_id):
        old, new = self.tick, self.tick + 1
        p = pose(new)
        prev = pose(old)
        if p["y_mm"] != prev["y_mm"] and (p["x_mm"] != -174 or prev["x_mm"] != -174):
            raise RuntimeError("Lateral travel requires a fully retracted carriage")
        if owner(old) != owner(new):
            if p["frame"] in (196, 138):
                if (p["x_mm"], p["y_mm"], p["comb_lift_mm"]) != (-80, -144, 3.75):
                    raise RuntimeError("Cassette handoff outside open indexed slot")
            elif (p["x_mm"], p["y_mm"], p["retainer_deflection_mm"]) != (0, -32, 0):
                raise RuntimeError("Stage handoff requires seated glass and retainer")
            if p["jaw_open_mm"] != (2 if owner(new) == SLOT else 0):
                raise RuntimeError("Jaw position interlock")
            self.world.ledger.move(GAUGE, owner(new), op_id)
        self.tick = new
        self.persist()


def build_loader(world, scope, directory, resume=None):
    device = Loader(world, scope, directory / "loader-state.json", resume)
    srv = make_server(
        world, "simlab-cassette-loader", state_dir=directory / "device-state"
    )
    dev = simulated_device(
        srv,
        LOADER,
        name="Left-hand slide cassette",
        capabilities=["triact.slide-loader"],
        resources=[LOADER + "/transfer"],
        identity={
            "manufacturer": "TriAct",
            "model": "slot 04 kinematic twin",
            "firmwareVersion": "1",
        },
        description="One reviewed slot-04 slide path in a six-place cassette. Ownership and poses are simulated.",
    )
    host = TwinHost(world, dev)
    count = Range(0, None, unit="1", integer=True)
    fields = {
        "format": count,
        "tick": count,
        "frame": count,
        "seed": count,
        "design_sha256": str,
        "x_mm": "mm",
        "y_mm": "mm",
        "z_mm": "mm",
        "jaw_open_mm": "mm",
        "retainer_deflection_mm": "mm",
        "comb_lift_mm": "mm",
        "gauge_owner": str,
        "stage": str,
        "gripper": str,
        "slots": Array(str, min_items=6, max_items=6),
    }

    @dev.property(schema=fields, evidence="simulated")
    def transfer_state():
        """Simulated stage, gripper and cassette ownership and the last committed frame."""
        return device.snapshot()

    @dev.action(
        effect="reversible",
        idempotency="absolute",
        completion_evidence="reported",
        cancel="supported",
        max_duration_ms=10000,
        output=fields,
    )
    async def advance(
        ctx,
        direction: OneOf("load", "return"),
        slide_id: str,
        slot_number: Range(1, 6, integer=True, unit="1"),
        expected_tick: Range(0, None, integer=True, unit="1"),
    ):
        """Advance to the next keyed checkpoint only if the expected cursor, optical park and inventory agree."""
        host.begin(ctx)
        if device.native is not None:
            raise DeviceFault(
                "Use the installed serial loader controller", effect="none"
            )
        try:
            device.check(direction, slide_id, slot_number, expected_tick)
            if device.active:
                raise ValueError("Transfer in progress")
        except ValueError as exc:
            raise DeviceFault(
                str(exc),
                proof="cursor, occupancy or park interlock before motion",
                effect="none",
            ) from exc
        device.active = True
        try:
            n = device.tick % CYCLE
            stop = device.tick + min(i for i in CHECKS if i > n) - n
            while device.tick < stop:
                if await host.elapse(ctx, 1 / 24):
                    raise Canceled(
                        effect="unverified" if device.tick != expected_tick else "none",
                        detail=f"Held at saved transfer tick {device.tick}",
                    )
                try:
                    device.check(direction, slide_id, slot_number, device.tick)
                except ValueError as exc:
                    raise DeviceFault(
                        str(exc), partial=f"Held at saved transfer tick {device.tick}"
                    ) from exc
                device.commit_frame(ctx.operation_id)
            return host.log.end(ctx.operation_id, device.snapshot())
        finally:
            device.active = False

    @dev.action(
        effect="reversible",
        idempotency="relative",
        completion_evidence="reported",
        cancel="supported",
        max_duration_ms=16000,
        output=fields,
    )
    async def transfer_native(
        ctx,
        direction: OneOf("load", "return"),
        slide_id: str,
        slot_number: Range(1, 6, integer=True, unit="1"),
        expected_tick: Range(0, None, integer=True, unit="1"),
    ):
        """Execute one finite load or return on the installed serial controller."""
        if device.native is None:
            raise DeviceFault("A serial loader controller is required", effect="none")
        host.begin(ctx)
        result = await device.native.transfer(
            ctx, direction, slide_id, slot_number, expected_tick
        )
        return host.log.end(ctx.operation_id, result)

    @dev.on_stop(evidence="reported", max_duration_ms=200)
    async def halt(ctx):
        if device.native is not None:
            await device.native.stop()
        return None

    return srv, device
