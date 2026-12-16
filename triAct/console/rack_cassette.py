"""Serial loader firmware driving the registered gauge in the shared optical scene."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager, suppress
from enum import IntEnum
from pathlib import Path
import secrets
import time

from bhms.server.context import Canceled, DeviceFault
from triAct.loader.client import HubLoader, Op
from .cassette import confirm_loaded, empty_field, loader_state, park
from .exposure import adjust
from .micrometer import Calibration, Job, JobCancelled, acquisition_directory
from .micrometer_bench import write_json
from .rack_survey import rack_instrument, survey_on_rack
from .slide_loader import GAUGE, GRIP, LOADER, SLOT, STAGE, pose, slot


class Output(IntEnum):
    OFF = 0
    X_CLEAR = 1
    Y_STAGE = 2
    Y_SLOT = 3
    INDEX = 4
    X_STAGE = 5
    X_SLOT = 6
    JAW_OPEN = 7
    JAW_GRIP = 8
    CLIP_OPEN = 9
    CLIP_CLOSE = 10
    GATE_OPEN = 11
    GATE_CLOSE = 12
    HOLD = 13


# Coordinates come from the same reviewed motion keys as the standalone cassette.
REFERENCE = pose(0)
CLEAR_X, SLOT_Y = REFERENCE["x_mm"], REFERENCE["y_mm"]
SLOT_X, STAGE_X, STAGE_Y = -80.0, 0.0, -32.0
GLASS_Z = REFERENCE["z_mm"]


def reviewed_shelves(design_sha):
    path = (
        Path(__file__).resolve().parents[1]
        / "design/magazine-travel/review/six-slot-travel.json"
    )
    raw = path.read_bytes()
    v = json.loads(raw)
    records = v["slots"]
    if (
        v["schema"] != "triact.magazine-travel/1"
        or not v["pass"]
        or v["source_sha256"] != design_sha
        or v["park_frame"] != REFERENCE["frame"]
        or v["index"]["intrusions"]
        or v["index"]["stowed_glass_count"] != 6
        or [r["slot"] for r in records] != list(range(1, 7))
    ):
        raise ValueError(
            "The six-shelf clearance report does not match the installed microscope"
        )
    for r in records:
        if (
            not r["pass"]
            or r["source_sha256"] != design_sha
            or r["payload_hits"]
            or r["carriage_hits"]
            or r["selected_center_mm"] != [SLOT_X, SLOT_Y, GLASS_Z]
            or set(r["occupied_other_slots"]) != set(range(1, 7)) - {r["slot"]}
        ):
            raise ValueError(
                "Shelf transfer or loaded neighbours failed clearance validation"
            )
    return {r["slot"]: r["lift_z_mm"] for r in records}, hashlib.sha256(raw).hexdigest()


def approach(value, target, increment):
    return value + max(-increment, min(target - value, increment))


class CassettePlant:
    """The virtual contacts are functions of pose, glass position and inventory.

    The controller writes actuator requests only. It cannot write any witness.
    Coordinates advance independently in the requested mechanical degree of freedom.
    """

    def __init__(
        self, device, directory, sensors, actuator, cancel=None, slot_number=4
    ):
        self.device = device
        self.hub = device.rack.fixture.connection
        self.world = device.rack.scene.world
        self.scope = device.rack.scene.scope
        self.loader = self.scope.loader
        self.directory = Path(directory)
        self.sensors, self.actuator = sensors, actuator
        self.cancel = cancel
        self.x, self.y, self.jaw, self.clip, self.gate = CLEAR_X, SLOT_Y, 2.0, 0.0, 0.0
        if type(slot_number) is not int or not 1 <= slot_number <= 6:
            raise ValueError("Select a physical cassette shelf from 1 through 6")
        self.slot_number = slot_number
        self.home = slot(slot_number)
        self.heights, self.certificate = reviewed_shelves(self.loader.design)
        self.lift = self.heights[4]
        self.brake_position = 0.0
        self.index_trace = []
        # Prepare the commissioned inventory with five distinct registered blanks.
        # This occurs before the controller is enabled and outside the measured transfer.
        if self.home != SLOT:
            blank = self.occupants(self.home)
            if not blank or self.occupants(SLOT) != GAUGE:
                raise ValueError("Invalid initial cassette inventory")
            self.world.ledger.move(blank, "commissioning_tray", None)
            self.world.ledger.move(GAUGE, self.home, None)
            self.world.ledger.move(blank, SLOT, None)
            self.loader.slots[3], self.loader.slots[slot_number - 1] = blank, GAUGE
        self.registered = tuple(self.occupants(slot(i)) for i in range(1, 7))
        if len(set(self.registered)) != 6 or any(not item for item in self.registered):
            raise ValueError("Commissioning requires six unique physical slides")
        self.gauge_slot = slot_number
        self.material = GAUGE
        self.glasses = {slide: [SLOT_X, SLOT_Y] for slide in self.registered}
        self.tick = 0
        self.active = False
        self.uncertain = False
        self.abort = False
        self.reconcile = False
        self.setup_witnessed = False
        self.link = None
        self.receipts = []
        self.on_phase = None
        self.ledger_events = []
        self.loader.native = self
        self.publish_contacts()
        self.loader.persist()

    async def witness_setup(self):
        """One independent simulated operator key edge at rack setup, before a job."""
        if self.active or self.setup_witnessed:
            raise RuntimeError("This fixture already has a setup witness")
        self.publish_contacts()
        await asyncio.sleep(0.015)
        self.reconcile = True
        self.publish_contacts()
        await asyncio.sleep(0.015)
        self.reconcile = False
        self.publish_contacts()
        self.setup_witnessed = True

    @property
    def clear(self):
        return (
            not self.active
            and not self.uncertain
            and self.x == CLEAR_X
            and self.jaw == 2.0
        )

    @property
    def glass(self):
        return self.glasses[self.material]

    @property
    def braked(self):
        return self.brake_position == 0.0 and self.lift in self.heights.values()

    @property
    def brake_free(self):
        return self.brake_position == 2.45

    def move_index_brake(self, release):
        # A spring can fully seat the dog only at a registered pocket. The
        # increment models successive geometric positions, not a solenoid speed.
        stop = 2.45 if release else (0.0 if self.lift in self.heights.values() else 1.1)
        self.brake_position = approach(self.brake_position, stop, 1.1)

    def occupants(self, site):
        occupants = self.world.ledger.containers_at(site)
        if len(occupants) > 1:
            raise ValueError(f"Conflicting occupancy at {site}")
        return occupants[0] if occupants else ""

    def snapshot(self):
        return dict(
            format=2,
            seed=self.world.seed,
            design_sha256=self.loader.design,
            tick=self.tick,
            frame=0,
            x_mm=self.x,
            y_mm=self.y,
            z_mm=GLASS_Z,
            jaw_open_mm=self.jaw,
            retainer_deflection_mm=self.clip,
            comb_lift_mm=self.gate,
            gauge_owner=self.world.ledger.location(GAUGE),
            stage=self.occupants(STAGE),
            gripper=self.occupants(GRIP),
            slots=[self.occupants(slot(i)) for i in range(1, 7)],
        )

    def parked(self):
        return (
            not self.scope.optics_moving()
            and self.scope.magnification == 10
            and abs(self.scope.true_z_um() - 20.0) <= 1
            and max(abs(x - 1024.0) for x in self.scope.true_xy_um()) <= 1
        )

    def contacts(self):
        # The thickness fixture is a single known 75 x 25 x 1 mm gauge, with two edge pads.
        # Stage/slot registered means both seating lands coincide with the glass datum.
        flag = next((i for i, h in self.heights.items() if self.lift == h), None)
        plane_glass = []
        for shelf, name in enumerate(self.registered, 1):
            site = self.world.ledger.location(name)
            height = (
                GLASS_Z + self.lift - self.heights[shelf]
                if site == slot(shelf)
                else GLASS_Z
            )
            if abs(height - GLASS_Z) < 0.01:
                plane_glass.append(self.glasses[name])

        def seated(x, y):
            return any(point == [x, y] for point in plane_glass)

        def empty(x, y):
            return all(abs(p[1] - y) >= 25 or abs(p[0] - x) >= 75 for p in plane_glass)

        at_stage = seated(STAGE_X, STAGE_Y)
        stage_empty = empty(STAGE_X, STAGE_Y)
        count_at_grip = (
            sum(p == [self.x, self.y] for p in plane_glass) if self.jaw == 0 else 0
        )
        pads_touch = count_at_grip > 0
        at_slot = flag is not None and seated(SLOT_X, SLOT_Y)
        slot_empty = flag is not None and empty(SLOT_X, SLOT_Y)
        b = {
            1: True,  # independent local NC guard chain
            2: True,
            3: self.x == CLEAR_X,
            4: self.x == STAGE_X,
            5: self.x == SLOT_X,
            6: self.y == STAGE_Y,
            7: self.y == SLOT_Y,
            8: flag is not None,
            9: flag is not None and (flag - 1) & 1,
            10: flag is not None and (flag - 1) & 2,
            11: flag is not None and (flag - 1) & 4,
            12: self.jaw == 2.0,
            13: self.jaw == 0.0,
            14: pads_touch,
            15: at_stage,
            16: at_slot,
            17: self.clip == 1.4,
            18: self.clip == 0.0,
            19: self.gate == 3.75,
            20: self.gate == 0.0,
            21: self.braked,
            29: self.brake_free,
            22: True,
            23: count_at_grip == 1,
            24: self.parked(),
            25: self.reconcile,
            26: stage_empty,
            27: slot_empty,
            28: self.jaw == 2.0,
        }
        return sum(1 << i for i, closed in b.items() if closed)

    def publish_contacts(self):
        temp = self.sensors.with_suffix(".pending")
        temp.write_text(hex(self.contacts()))
        temp.replace(self.sensors)

    def move_glass(self, target, op):
        before = self.world.ledger.location(self.material)
        if target == before:
            return
        if self.occupants(target):
            raise RuntimeError("Destination already holds a slide")
        self.world.ledger.move(self.material, target, op)
        self.ledger_events.append(
            dict(
                operation=op,
                slide_id=self.material,
                slot=self.slot_number,
                before=before,
                after=target,
                x_mm=self.x,
                y_mm=self.y,
                jaw_mm=self.jaw,
                clip_mm=self.clip,
                comb_mm=self.gate,
            )
        )

    def apply(self, output, requested_slot, op, index_outputs=0):
        if output in (Output.OFF, Output.HOLD):
            self.move_index_brake(release=False)
            return
        if requested_slot != self.slot_number:
            raise ValueError("Output slot disagrees with the commissioned material")
        if not self.parked():
            raise ValueError("Optical park changed during transfer")
        before = (
            self.x,
            self.y,
            self.jaw,
            self.clip,
            self.gate,
            self.lift,
            self.world.ledger.location(self.material),
        )
        if output in (Output.Y_STAGE, Output.Y_SLOT):
            if self.x != CLEAR_X:
                raise RuntimeError("Crossfeed would move with the gripper extended")
            self.y = approach(
                self.y, STAGE_Y if output == Output.Y_STAGE else SLOT_Y, 14.0
            )
        elif output in (Output.X_CLEAR, Output.X_STAGE, Output.X_SLOT):
            if output == Output.X_SLOT and (self.y != SLOT_Y or self.gate != 3.75):
                raise RuntimeError("Cassette approach outside open shelf")
            if output == Output.X_STAGE and self.y != STAGE_Y:
                raise RuntimeError("Stage approach outside stage lane")
            self.x = approach(
                self.x,
                {
                    Output.X_CLEAR: CLEAR_X,
                    Output.X_STAGE: STAGE_X,
                    Output.X_SLOT: SLOT_X,
                }[output],
                12.0,
            )
        elif output == Output.INDEX:
            if (
                self.x != CLEAR_X
                or self.gate != 0
                or self.jaw != 2
                or self.y != SLOT_Y
                or self.occupants(GRIP)
            ):
                raise RuntimeError(
                    "Lift requires retracted X, cassette lane, open empty jaws and closed comb"
                )
            target = self.heights[requested_slot]
            # The spring brake and optical index flags are separate contacts.
            # Only the firmware's positive STEP gate may advance the lift.
            self.move_index_brake(release=bool(index_outputs & 2))
            if index_outputs & 4:
                if not self.brake_free or not index_outputs & 1:
                    raise RuntimeError(
                        "Index step enabled without a released brake and Z torque"
                    )
                self.lift = approach(self.lift, target, 0.75)
            detent = next((i for i, h in self.heights.items() if self.lift == h), None)
            observation = dict(
                lift_z_mm=self.lift,
                one_hot=(1 << (detent - 1)) if detent else 0,
                braked=self.braked,
                brake_free=self.brake_free,
            )
            if not self.index_trace or self.index_trace[-1] != observation:
                self.index_trace.append(observation)
        elif output in (Output.JAW_OPEN, Output.JAW_GRIP):
            self.jaw = approach(
                self.jaw, 2.0 if output == Output.JAW_OPEN else 0.0, 0.25
            )
        elif output in (Output.CLIP_OPEN, Output.CLIP_CLOSE):
            self.clip = approach(
                self.clip, 1.4 if output == Output.CLIP_OPEN else 0.0, 0.2
            )
        elif output in (Output.GATE_OPEN, Output.GATE_CLOSE):
            self.gate = approach(
                self.gate, 3.75 if output == Output.GATE_OPEN else 0.0, 0.5
            )
        then = before[-1]
        if then == GRIP:
            if self.jaw == 0:
                self.glass[:] = [self.x, self.y]
            elif self.glass != [SLOT_X, SLOT_Y]:
                raise RuntimeError("Gripper opened away from a supporting shelf")
        if (
            then == self.home
            and self.jaw == 0
            and self.gate == 3.75
            and self.glass == [self.x, self.y]
            and output == Output.JAW_GRIP
        ):
            self.move_glass(GRIP, op)
        elif (
            then == STAGE
            and self.jaw == 0
            and self.clip == 1.4
            and self.glass == [self.x, self.y]
            and output == Output.CLIP_OPEN
        ):
            self.move_glass(GRIP, op)
        elif (
            then == GRIP
            and self.glass == [STAGE_X, STAGE_Y]
            and self.clip == 0
            and output == Output.CLIP_CLOSE
        ):
            self.move_glass(STAGE, op)
        elif (
            then == GRIP
            and self.glass == [SLOT_X, SLOT_Y]
            and self.jaw == 2
            and self.gate == 3.75
            and output == Output.JAW_OPEN
        ):
            self.move_glass(self.home, op)
        after = (
            self.x,
            self.y,
            self.jaw,
            self.clip,
            self.gate,
            self.lift,
            self.world.ledger.location(self.material),
        )
        if after != before:
            self.tick += 1
            self.world.record(
                "native-loader",
                "plant_motion",
                {
                    "output": output.name,
                    "x_mm": self.x,
                    "y_mm": self.y,
                    "glass_owner": after[-1],
                    "geometry_tick": self.tick,
                },
                op,
            )
            self.loader.persist()

    async def stop(self):
        self.abort = True
        if self.link:
            await asyncio.to_thread(self.link.command, Op.STOP)

    async def transfer(self, ctx, direction, slide, selected, expected):
        if (
            self.active
            or self.uncertain
            or direction not in ("load", "return")
            or type(selected) is not int
            or not 1 <= selected <= 6
            or self.registered[selected - 1] != slide
            or expected != self.tick
            or not self.clear
        ):
            raise DeviceFault(
                "Inspect the material identity, shelf, cursor and clear carriage before transfer",
                effect="none",
            )
        home = slot(selected)
        src, dst = (home, STAGE) if direction == "load" else (STAGE, home)
        wanted = list(self.registered)
        if direction == "return":
            wanted[selected - 1] = ""
        observed = [self.occupants(slot(i)) for i in range(1, 7)]
        if (
            observed != wanted
            or self.occupants(src) != slide
            or self.occupants(dst)
            or self.occupants(GRIP)
            or not self.parked()
            or not self.braked
            or self.gate != 0.0
            or self.clip != 0.0
        ):
            raise DeviceFault(
                "Park, all registered neighbours and both material stations must agree",
                effect="none",
            )
        previous_target = self.material, self.slot_number, self.home
        self.material, self.slot_number, self.home = slide, selected, home
        self.active = True
        self.abort = False
        port = self.hub.port(9)
        received = False
        may_have_taken = False
        phases = []
        try:
            state = await asyncio.to_thread(self.hub.info)
            if state.active:
                raise RuntimeError("Another hub port owns motor power")
            may_have_taken = True
            await asyncio.to_thread(port.power_on, state.generation)
            self.link = HubLoader(self.hub, port.window)
            rd = await asyncio.to_thread(self.link.command, Op.READ)
            if rd.owner or rd.mode:
                raise RuntimeError("The loader already has a local owner")
            owner = secrets.randbits(32) or 1

            async def send(verb, seq, arg=0):
                st = await asyncio.to_thread(
                    self.link.command,
                    verb,
                    boot=rd.boot,
                    owner=owner,
                    sequence=seq,
                    argument=arg,
                )
                if st.status:
                    raise RuntimeError(
                        f"Serial loader refused {verb.name}, status {st.status}"
                    )
                return st

            claim = await send(Op.CLAIM, 1, 1800)
            if claim.owner != owner or claim.boot != rd.boot:
                raise RuntimeError("Ownership changed")
            received = True
            verb = Op.LOAD_STAGE if direction == "load" else Op.RETURN_SLOT
            cmd = await send(verb, 2, self.slot_number)
            seq = cmd.sequence
            rdstate = cmd
            renew_at = time.monotonic() + 0.20
            deadline = time.monotonic() + 10
            while True:
                if (
                    self.abort
                    or ctx.cancelled.is_set()
                    or (self.cancel and self.cancel())
                ):
                    raise Canceled(
                        effect="unverified",
                        detail="Local transfer interrupted; inspect custody",
                    )
                if time.monotonic() > deadline:
                    raise RuntimeError("Serial loader transfer deadline")
                try:
                    words = self.actuator.read_text().split()
                except FileNotFoundError:
                    words = []
                if len(words) == 2:
                    self.apply(
                        Output(int(words[0])),
                        int(words[1]),
                        ctx.operation_id,
                        rdstate.index_outputs,
                    )
                self.publish_contacts()
                now = time.monotonic()
                if now >= renew_at:
                    seq += 1
                    rdstate = await send(Op.RENEW, seq, 1800)
                    renew_at = now + 0.20
                else:
                    rdstate = await asyncio.to_thread(self.link.command, Op.READ)
                if (
                    rdstate.boot != rd.boot
                    or rdstate.owner != owner
                    or rdstate.fault
                    or rdstate.command != cmd.sequence
                ):
                    raise RuntimeError(
                        f"Serial loader lost command ownership or faulted: {rdstate}"
                    )
                if not phases or phases[-1]["phase"] != rdstate.phase:
                    phases.append(
                        {
                            "phase": rdstate.phase,
                            "action": rdstate.action,
                            "command_sequence": rdstate.command,
                            "sensors": rdstate.sensors,
                            "geometry_tick": self.tick,
                        }
                    )
                    if self.on_phase is not None:
                        self.on_phase(phases[-1], self.snapshot())
                if rdstate.landed and not rdstate.mode:
                    if (
                        self.occupants(dst) != slide
                        or self.occupants(src)
                        or self.occupants(GRIP)
                    ):
                        raise RuntimeError(
                            "Independent ledger disagrees with controller landing"
                        )
                    break
                await asyncio.sleep(0.003)
            await send(Op.RELEASE, seq + 1)
            received = False
            self.receipts.append(
                dict(
                    operation=ctx.operation_id,
                    direction=direction,
                    slide_id=slide,
                    command=cmd.sequence,
                    boot=rd.boot,
                    owner=owner,
                    slot=self.slot_number,
                    phases=phases,
                    reported_landed=True,
                    terminal_sensors=rdstate.sensors,
                )
            )
            return self.snapshot()
        except BaseException:
            self.uncertain = received or self.tick != expected
            if not self.uncertain:
                self.material, self.slot_number, self.home = previous_target
            raise
        finally:
            if self.link and received:
                with suppress(OSError, RuntimeError):
                    await asyncio.to_thread(self.link.command, Op.STOP)
            try:
                if may_have_taken:
                    await asyncio.to_thread(port.withdraw)
            except BaseException:
                self.uncertain = True
                raise
            finally:
                self.active = False
                self.link = None
                self.publish_contacts()
                self.loader.persist()


@asynccontextmanager
async def cassette_instrument(
    directory,
    seed,
    cancel,
    *,
    stand,
    slot_number=4,
    beam_reference=False,
    calibration_dir=None,
):
    sensor = directory / "loader-contacts.txt"
    actuator = directory / "loader-output.txt"
    async with rack_instrument(
        directory,
        seed,
        cancel,
        cassette=True,
        stand=stand,
        loader_sensors=sensor,
        loader_actuators=actuator,
        beam_reference=beam_reference,
        calibration_dir=calibration_dir,
    ) as device:
        plant = CassettePlant(
            device, directory, sensor, actuator, cancel, slot_number=slot_number
        )
        await plant.witness_setup()
        device.loader = plant
        yield device, plant


async def transfer_slide(
    job, direction, slide, selected, expected_tick, reason, home_slots
):
    await job.guard()
    camera = job.device.camera
    current = await loader_state(camera)
    if expected_tick != current["tick"]:
        raise ValueError("Cassette state has changed. Read the inventory again.")
    if home_slots[selected - 1] != slide:
        raise ValueError("Slide identity disagrees with its registered home slot.")
    shelf = current["slots"][selected - 1]
    source, destination = (
        (shelf, current["stage"]) if direction == "load" else (current["stage"], shelf)
    )
    if source != slide or destination or current["gripper"]:
        raise ValueError(
            "Source, destination or gripper occupancy prevents this transfer."
        )
    await park(job)

    def phase_update(phase, inventory):
        action = Output(phase["action"]).name.lower().replace("_", " ")
        job.event(
            "status",
            f"Loader reports {action}.",
            loader_phase=phase,
            loader=inventory,
            slide_id=slide,
            slot_number=selected,
            phase=direction,
        )

    job.device.loader.on_phase = phase_update
    try:
        landed, receipt = await camera.invoke(
            LOADER,
            "transfer_native",
            dict(
                direction=direction,
                slide_id=slide,
                slot_number=selected,
                expected_tick=expected_tick,
            ),
        )
    except RuntimeError as exc:
        if job.cancel and job.cancel():
            raise JobCancelled(
                "Slide transfer stopped. Its last custody and pose are saved."
            ) from exc
        raise
    finally:
        job.device.loader.on_phase = None
    new = await loader_state(camera)
    slots = current["slots"].copy()
    slots[selected - 1] = "" if direction == "load" else slide
    if (
        landed != new
        or new["slots"] != slots
        or new["gripper"]
        or new["stage"] != (slide if direction == "load" else "")
        or new["tick"] <= expected_tick
    ):
        raise RuntimeError(
            "The reported transfer and independent final inventory disagree."
        )
    job.event(
        "move",
        reason,
        axis="loader",
        operation=receipt,
        loader=new,
        phase=direction,
        slide_id=slide,
        slot_number=selected,
    )
    return new


def run_rack_cassette_job(
    run_dir,
    emit,
    *,
    seed=7,
    cancel=None,
    calibration_dir=None,
    stand="reference",
    slot_number=4,
):
    directory = Path(run_dir).resolve()

    async def perform():
        async with cassette_instrument(
            directory, seed, cancel, stand=stand, slot_number=slot_number
        ) as (device, plant):
            memory = Calibration(
                calibration_dir or directory.parent / "calibrations",
                await device.fingerprint(),
            )
            job = Job(device, directory, emit, cancel, memory)

            initial = plant.snapshot()
            await park(job)
            await adjust(
                job,
                "beam_path",
                "camera",
                "Open the photo path to witness an empty stage.",
            )
            await adjust(
                job,
                "brightness_pct",
                45,
                "Set illumination for the independent occupancy image.",
            )
            before = await empty_field(
                job, "Record the empty stage before the native loader starts."
            )
            loaded = await transfer_slide(
                job,
                "load",
                GAUGE,
                slot_number,
                initial["tick"],
                "The stage supports the gauge.",
                initial["slots"],
            )
            loaded_frame = await confirm_loaded(job, before)
            await adjust(
                job,
                "brightness_pct",
                15,
                "Restore the initial lamp setting for the exposure survey.",
            )
            result = await survey_on_rack(
                device,
                directory,
                emit,
                cancel=cancel,
                calibration_dir=calibration_dir,
                job=job,
                publish=False,
            )
            returned = await transfer_slide(
                job,
                "return",
                GAUGE,
                slot_number,
                loaded["tick"],
                f"Slot {slot_number:02d} retains the returned gauge.",
                initial["slots"],
            )
            if (
                returned["slots"] != initial["slots"]
                or returned["stage"]
                or returned["gripper"]
            ):
                raise RuntimeError(
                    "Terminal inventory disagrees with the six starting slots"
                )
            after = await empty_field(
                job,
                f"Verify an empty stage after the gauge returns to slot {slot_number:02d}.",
            )
            result["transfer"] = dict(
                slide_id=GAUGE,
                slot=slot_number,
                design_sha256=returned["design_sha256"],
                start_tick=initial["tick"],
                end_tick=returned["tick"],
                final_owner=returned["gauge_owner"],
                empty_before=before,
                loaded_frame=loaded_frame,
                empty_after=after,
                terminal_state=dict(job.state),
                controller="native RP2040 loader logic behind hub EXT",
                witness="simulated geometric contacts and camera",
                layout="independent axis motion to reviewed six-slot datums",
                magazine_certificate_sha256=plant.certificate,
                index_trace=plant.index_trace,
                ledger_events=plant.ledger_events,
                receipts=plant.receipts,
            )
            write_json(directory / "measurement.json", result)
            job.event(
                "measurement",
                f"Gauge returned to slot {slot_number:02d}. Ring spacing {result['value']:.2f} ± {result['uncertainty']:.2f} µm.",
                **result,
            )
            return result

    with acquisition_directory(directory):
        return asyncio.run(perform())
