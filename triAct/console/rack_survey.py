"""Acquire a ruled-slide measurement through nine native instances of the pod firmware."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import numpy as np

from .micrometer import Calibration, Job, JobCancelled, acquisition_directory
from .micrometer_bench import (
    Instrument,
    JOG_PROFILE,
    TargetScope,
    bench,
    check_jog,
    write_json,
)
from .stand_optics import AXES, validate_optic
from .turret_seek import arrival_key, dry_route, find_seat, journey_receipt
from .exposure import adjust
from .remote_optics import LinkageSettings, RemoteLinkages, port_at
from bhms.client.client import Client
from bhms.server.context import DeviceFault
from triAct.design.rotary_geometry import (
    MOTOR_STEPS_PER_SPINDLE_TURN,
    TURRET_DETENT_STEPS,
    dry_seat_positions,
)
from triAct.firmware.hub.load_fixture import load_profiles
from triAct.firmware.gateway import Commission, device_server
from triAct.firmware.hub.fixture import native_fixture

PULSES_PER_TURN = MOTOR_STEPS_PER_SPINDLE_TURN
# Assumed fixture travel in motor microsteps, calibrated to this virtual stand only.
WINDOWS = {
    "focus_fine": (-360, 360),
    "focus_coarse": (-6, 27),
    "stage_x_knob": (-188, 190),
    "stage_y_knob": (-188, 190),
    "objective": (0, 85),
    "brightness_pct": (-45, 255),
    "iris_pct": (-40, 120),
    "beam_path": (0, 35),
    "condenser_mm": (-300, 100),
}
# Independent synthetic commissioning witnesses, measured from the 10x starting position.
# The Gemko drawing carries 4x, 10x, 40x and oil 100x. Travel here follows the three
# contiguous dry detents through 10x; the numbers are not fitted stand measurements.
LENSES = {
    "reference": {10: 0, 20: 85},
    "gemko": {4: -TURRET_DETENT_STEPS, 10: 0, 40: TURRET_DETENT_STEPS},
}
SIMLAB_INDEX = {4: 0, 10: 1, 20: 2, 40: 3}
INITIAL = dict(brightness_pct=15.0, iris_pct=40.0, beam_path="ocular", condenser_mm=1.0)
SCALE = dict(brightness_pct=1 / 3, iris_pct=1 / 2, condenser_mm=1 / 100)


class DrivenScope(TargetScope):
    """The optical server offers readings and capture. All motion comes from the rack."""

    turret_indexing = False

    def capture(self, *args, **kwargs):
        if (
            hasattr(self, "beam_selector_read")
            and self.beam_selector_read() != self.illumination.settings["beam_path"]
        ):
            from simlab.twins.microscope import CameraUnavailable

            raise CameraUnavailable(
                "AX08 independent selector is between ports or no longer matches the optical state"
            )
        if self.turret_indexing:
            from simlab.twins.microscope import CameraUnavailable

            raise CameraUnavailable("Objective indexing has not settled")
        return super().capture(*args, **kwargs)

    def optics_moving(self):
        if (
            hasattr(self, "beam_selector_read")
            and self.beam_selector_read() != self.illumination.settings["beam_path"]
        ):
            return True
        return self.turret_indexing or super().optics_moving()

    def _drive_only(self, *_args, **_kwargs):
        raise DeviceFault(
            "Use a commissioned rotary port to move the rack.",
            effect="none",
            proof="The optical endpoint has no motor bus.",
        )

    begin_z = begin_xy = begin_objective = _drive_only


class Scene:
    scope_type = DrivenScope

    def __init__(self, stand, objective_search=None, beam_profile=None):
        self.beam_profile = beam_profile
        self.stand = stand
        self.seek_radius = (
            20 if (stand == "gemko" and objective_search is not False) else 0
        )
        self.linkage_settings = (
            LinkageSettings(INITIAL["iris_pct"]) if stand == "gemko" else None
        )
        self.remote = (
            RemoteLinkages(self.linkage_settings) if self.linkage_settings else None
        )
        self.detents = LENSES[stand]
        stops = (
            dry_seat_positions()
            if stand == "gemko"
            else {v: k for k, v in self.detents.items()}
        )
        self.objective_at = {
            position: SIMLAB_INDEX[mag] for position, mag in stops.items()
        }
        self.windows = dict(
            WINDOWS,
            objective=(
                min(self.objective_at) - self.seek_radius,
                max(self.objective_at) + self.seek_radius,
            ),
        )

        if self.remote:
            self.windows.update(self.linkage_settings.windows)
        if beam_profile:
            self.windows["beam_path"] = tuple(beam_profile["motor_window"])

    def attach(self, world, scope):
        self.world, self.scope = world, scope
        self.between_detents = set()
        self.pending = {}
        if self.beam_profile:
            # Only the independent virtual sensor sees the distal slider.
            self.scope.beam_selector_read = (
                lambda: port_at(self.remote.output["beam_path"]) or "transit"
            )
        self.scope.beam_motor_moving = False
        self.scope.lens_indices = tuple(dict.fromkeys(self.objective_at.values()))
        self.scope.illumination.settings.update(INITIAL)

    def update_motion(self):
        self.scope.optical_pods_moving = len(self.pending) + len(self.between_detents)
        self.scope.beam_motor_moving = "beam_path" in self.pending.values()
        self.scope.turret_motor_moving = "objective" in self.pending.values()
        self.scope.turret_station_open = "objective" in self.between_detents

    def apply(self, control, count, delta, cause):
        if not delta:
            return
        if self.remote and control in self.linkage_settings.windows:
            # Only the rack plant receives applied downstream motion, including partial moves.
            value, pose = self.remote.apply(control, count)
            if value is None:
                self.between_detents.add(control)
            else:
                self.between_detents.discard(control)
                self.scope.illumination.settings[control] = value
                self.scope.illumination.revision += 1
            self.update_motion()
            self.world.record(
                "native-rack",
                "remote_linkage",
                {
                    "pod_axis": AXES[control],
                    "applied_knob_pulses": count,
                    "optical_setting": value,
                    **pose,
                },
                cause,
            )
            return
        stops = {"objective": self.objective_at, "beam_path": (0, 35)}
        if control in stops:
            if count not in stops[control]:
                self.between_detents.add(control)
                self.update_motion()
                self.world.record(
                    "native-rack",
                    "between_detents",
                    {"pod_axis": AXES[control], "position": count},
                    cause,
                )
                return
            self.between_detents.discard(control)
            self.update_motion()
        if control in JOG_PROFILE:
            self.world.turn_joint(control, delta / PULSES_PER_TURN * math.tau, cause)
        elif control == "objective":
            elapsed = TargetScope.begin_objective(
                self.scope, self.objective_at[count], cause
            )
            self.world.step(elapsed)
            self.scope.finish_objective(cause)
        else:
            if control == "beam_path":
                value = "ocular" if count == 0 else "camera"
            else:
                value = INITIAL[control] + count * SCALE[control]
            self.scope.illumination.settings[control] = value
            self.scope.illumination.revision += 1
        self.world.record(
            "native-rack",
            "plant_motion",
            {"pod_axis": AXES[control], "motor_steps": delta},
            cause,
        )


@dataclass
class Channel:
    client: Client
    device: str
    plant: object
    position: int = 0


class Rack:
    def __init__(self, channels, scene, cancel, fixture):
        self.channels, self.scene, self.cancel, self.fixture = (
            channels,
            scene,
            cancel,
            fixture,
        )

    async def move(self, control, pulses, *, reservation=None):
        if self.cancel and self.cancel():
            raise JobCancelled("Rack acquisition stopped before the next move.")
        ch = self.channels[control]
        if not pulses:
            obs = (
                await ch.client.properties_read(ch.device, "spindle_edges", fresh=True)
            ).observation
            if obs.quality == "stale":
                obs = (
                    await ch.client.properties_read(
                        ch.device, "spindle_edges", fresh=True
                    )
                ).observation
            if obs.quality != "valid" or obs.value is None:
                raise RuntimeError(f"{ch.device} has no valid spindle reading.")
            return dict(
                device=ch.device,
                pod_axis=AXES[control],
                action="read_spindle",
                effect="none",
                result={"encoder_edges": obs.value},
            )
        action = "trim_relative" if abs(pulses) < 5 else "move_relative"
        lease = (
            reservation
            or (await ch.client.leases_acquire([ch.device], 6000)).lease.lease_id
        )
        if reservation:
            await ch.client.leases_renew(lease, 6000)
        op_id = None
        token = uuid4().hex
        self.scene.pending[token] = control
        self.scene.update_motion()
        renew_at = asyncio.get_running_loop().time() + 2.0
        try:
            reply = await ch.client.actions_invoke(
                ch.device,
                action,
                {"pulses": pulses},
                operation_key=uuid4().hex,
                lease_id=lease,
                wait_ms=0,
            )
            op = reply.operation
            op_id = op.operation_id
            while not op.settled:
                if self.cancel and self.cancel():
                    raise JobCancelled("Operator stopped the active pod.")
                if asyncio.get_running_loop().time() >= renew_at:
                    await ch.client.leases_renew(lease, 6000)
                    renew_at = asyncio.get_running_loop().time() + 2.0
                op = (await ch.client.operations_wait(op_id, 100)).operation
            if op.state != "completed":
                raise RuntimeError(f"{ch.device} {action} ended {op.state}: {op.error}")
            result = dict(op.result)
            return {
                "id": op_id,
                "device": ch.device,
                "action": action,
                "arguments": {"pulses": pulses},
                "pod_axis": AXES[control],
                "effect": op.effect,
                "result": result,
            }
        except BaseException:
            await ch.client.stop(
                "Interrupted rack motion.", device_ids=[ch.device], wait_ms=2000
            )
            raise
        finally:
            try:
                # The optical scene follows the native plant's applied steps even after a partial
                # movement. This side channel is inaccessible to the agent's camera algorithm.
                physical = int.from_bytes(
                    os.pread(ch.plant.fileno(), 8, 0), "little", signed=True
                )
                self.scene.apply(control, physical, physical - ch.position, op_id)
                ch.position = physical
            finally:
                self.scene.pending.pop(token, None)
                self.scene.update_motion()
                if not reservation:
                    await ch.client.leases_release(lease)


@asynccontextmanager
async def native_rack(
    directory,
    scene,
    cancel,
    *,
    loader_sensors=None,
    loader_actuators=None,
    drive_loads=None,
):
    async with AsyncExitStack() as stack:
        fixture = stack.enter_context(
            native_fixture(
                loader_sensors=loader_sensors,
                loader_actuators=loader_actuators,
                drive_loads=drive_loads,
            )
        )
        sockets = Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix="triact-rack-"))
        )
        channels = {}
        for control, axis in AXES.items():
            number = int(axis[2:])
            port = fixture.connection.port(number)
            plant = fixture.plants[number]
            uid = "0123456789abcdef" + format(0x13579BD0 + int(axis[2:]), "08x")
            baseline = port.read()
            if (
                baseline.uid != uid
                or baseline.boot != 1
                or baseline.encoder
                or baseline.permit
                or baseline.vm_mv >= 1000
            ):
                raise RuntimeError(
                    "Native fixture disagrees with its initial commissioned witness"
                )
            load = (drive_loads or {}).get(number)
            lower, upper = scene.windows[control]
            play = {}
            if (
                control == "objective"
                and scene.seek_radius
                and load
                and load.upstream_backlash_pulses
            ):
                play = dict(
                    upstream_backlash_pulses=load.upstream_backlash_pulses,
                    initial_flank_pulses=load.upstream_backlash_pulses // 2,
                )
            if control == "beam_path" and scene.beam_profile:
                play = dict(
                    upstream_backlash_pulses=scene.beam_profile["upstream_width"],
                    initial_flank_pulses=scene.beam_profile["initial_upstream_flank"],
                )
            profile = Commission(
                axis,
                uid,
                1,
                0,
                0,
                0,
                0,
                lower,
                upper,
                1,
                load.period_ms if load else 2,
                max(400, upper - lower) if control == "objective" else 400,
                **play,
            )
            server, _ = device_server(
                port,
                profile,
                directory / "rack-state" / axis,
                simulated=True,
                switched_supply=True,
            )
            stack.push_async_callback(server.close)
            endpoint = "unix:" + str(sockets / axis)
            listener = await server.listen(endpoint)
            stack.push_async_callback(listener.close)
            client = await Client.connect(endpoint, strict=True)
            stack.push_async_callback(client.close)
            channels[control] = Channel(client, "triact-" + axis.lower(), plant)
        yield Rack(channels, scene, cancel, fixture), fixture.digest


class RackInstrument:
    turn_quantum = 1 / PULSES_PER_TURN

    def __init__(self, camera, rack, digest):
        self.camera, self.rack, self.digest = camera, rack, digest
        self.linkage_settings = rack.scene.linkage_settings
        self.unreferenced = set()
        self.turret_lock = asyncio.Lock()
        self.arrivals = {}
        self.beam_reference = None
        self.turret_event = lambda row: None

        self.descriptor = camera.descriptor
        self.epoch = camera.epoch
        self.observe = camera.observe
        self.snap = camera.snap

    async def fingerprint(self):
        state = await self.observe()
        profile = {k: state[k] for k in INITIAL}
        self.profile_optics = profile
        material = [
            "native-gauge-r1",
            self.digest,
            self.rack.scene.windows,
            self.rack.scene.detents,
            profile,
            INITIAL,
            SCALE,
            PULSES_PER_TURN,
        ]
        if self.linkage_settings:
            material.append(self.linkage_settings.registration())
        return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()

    async def turn(self, axis, rev):
        pulses = round(rev * PULSES_PER_TURN)
        if not pulses:
            raise ValueError(
                "Requested jog is less than half a native motor microstep."
            )
        check_jog(axis, pulses / PULSES_PER_TURN, await self.observe())
        return await self.rack.move(axis, pulses)

    async def drives_settled(self):
        ident = self.descriptor["optics_id"]
        obs = (
            await self.camera.clients[ident].properties_read(
                ident, "optical_drives_settled", fresh=True
            )
        ).observation
        if obs.quality != "valid" or type(obs.value) is not bool:
            raise RuntimeError("Optical-drive status is unavailable.")
        return obs.value

    async def turret_probe(self):
        ident = self.descriptor["optics_id"]
        obs = (
            await self.camera.clients[ident].properties_read(
                ident, "turret_seat", fresh=True
            )
        ).observation
        if obs.quality != "valid" or not isinstance(obs.value, dict):
            raise RuntimeError("No valid turret optical observation.")
        reading = obs.value
        return (reading["objective"] if reading["seated"] else None), {
            "id": f"{obs.epoch}/{obs.sequence}",
            **reading,
        }

    async def seek_objective(self, target):
        radius = self.rack.scene.seek_radius
        settings = self.rack.scene.detents
        ch = self.rack.channels["objective"]
        async with self.turret_lock:
            lease = (await ch.client.leases_acquire([ch.device], 6000)).lease.lease_id
            started = False
            try:
                state = (
                    await ch.client.properties_read(
                        ch.device, "commissioned_state", fresh=True
                    )
                ).observation
                if (
                    state.quality != "valid"
                    or not state.value["reference_valid"]
                    or state.value["motor_permit"]
                    or state.value["vm_mv"] >= 1000
                ):
                    raise RuntimeError(
                        "Turret lacks a stationary commissioned reference."
                    )
                state = state.value
                start, initial = await self.turret_probe()
                if start is None or "objective" in self.unreferenced:
                    raise RuntimeError(
                        "The turret needs a fresh seated lens reference before further travel."
                    )
                position = state["absolute_pulses"]
                if abs(position - settings[start]) > radius:
                    raise RuntimeError(
                        "Starting lens disagrees with the registered motor window."
                    )
                route = dry_route(settings, start, target, radius)
                if not route:
                    receipt = await self.rack.move("objective", 0)
                    if self.rack.cancel and self.rack.cancel():
                        raise JobCancelled(
                            "Objective verification stopped before completion."
                        )
                    return {**receipt, "objective_witness": initial}
                self.rack.scene.scope.turret_indexing = True
                path = []
                source = start
                moves = []

                async def leg(pulses, _):
                    nonlocal started
                    started = True
                    motion = await self.rack.move(
                        "objective", pulses, reservation=lease
                    )
                    moves.append(motion)
                    return motion

                for stop in route:
                    direction = 1 if settings[stop] > position else -1
                    landing = await find_seat(
                        station=stop,
                        origin=source,
                        origin_center=settings[source],
                        position=position,
                        center=settings[stop],
                        radius=radius,
                        lower=state["lower"],
                        upper=state["upper"],
                        max_move=state["max_move"],
                        learned=self.arrivals.get(arrival_key(stop, direction)),
                        move=leg,
                        probe=self.turret_probe,
                        event=self.turret_event,
                    )
                    if self.rack.cancel and self.rack.cancel():
                        raise JobCancelled(
                            "Objective indexing stopped before final optical confirmation."
                        )
                    observed, final = await self.turret_probe()
                    if self.rack.cancel and self.rack.cancel():
                        raise JobCancelled(
                            "Objective indexing stopped during final optical confirmation."
                        )
                    if observed != stop:
                        raise RuntimeError(
                            "The physical objective changed before final confirmation."
                        )
                    self.arrivals[arrival_key(stop, landing["direction"])] = (
                        position
                    ) = landing["landing"]
                    path.append(landing)
                    source = stop
                return journey_receipt(
                    uuid4().hex, state, moves, path, {"before": initial, "after": final}
                )
            except BaseException:
                if started:
                    self.unreferenced.add("objective")
                raise
            finally:
                self.rack.scene.scope.turret_indexing = False
                await ch.client.leases_release(lease)

    async def objective(self, magnification):
        detents = self.rack.scene.detents
        if magnification not in detents:
            raise ValueError(
                "Choose an installed dry objective: "
                + ", ".join(f"{mag}×" for mag in detents)
            )
        if self.rack.scene.seek_radius:
            return await self.seek_objective(magnification)
        if "objective" in self.unreferenced or not await self.drives_settled():
            raise RuntimeError(
                "The turret needs a fresh seated lens reference before further travel."
            )
        current = (await self.observe())["objective"]
        receipt = await self.rack.move(
            "objective", detents[magnification] - detents[current]
        )
        observed = (await self.observe())["objective"]
        if not await self.drives_settled() or observed != magnification:
            self.unreferenced.add("objective")
            raise RuntimeError(
                f"Objective failed to seat at {magnification}×. Last observed lens was {observed}×."
            )
        return receipt

    async def set_optic(self, control, value):
        value = validate_optic(control, value)
        if control in self.unreferenced or (
            control == "beam_path" and not await self.drives_settled()
        ):
            raise RuntimeError(
                f"{control} needs a fresh physical reference before further travel."
            )
        if control == "beam_path" and self.beam_reference:
            return await self.beam_reference.seek(self, value)
        if self.linkage_settings and control in self.linkage_settings.windows:
            return await self.set_linkage(control, value)
        current = (await self.observe())[control]
        delta = (
            35 * ((value == "camera") - (current == "camera"))
            if control == "beam_path"
            else round((value - current) / SCALE[control])
        )
        receipt = await self.rack.move(control, delta)
        height_observation = None
        if self.linkage_settings and control == "condenser_mm":
            height_observation = await self.camera.optical_observation()
            actual = height_observation.value[control]
        else:
            actual = (await self.observe())[control]
        if control == "beam_path":
            reached = await self.drives_settled() and value == actual
        else:
            reached = abs(value - actual) <= SCALE[control] / 2 + 1e-7
        if not reached:
            self.unreferenced.add(control)
            raise RuntimeError(
                f"{control} failed its independent readback. Requested {value}, observed {actual}."
            )
        if height_observation is not None:
            receipt["condenser_setting"] = {
                "requested_mm": value,
                "observed_mm": actual,
                "device": self.camera.descriptor["optics_id"],
                "property": "optical_state",
                "epoch": height_observation.epoch,
                "sequence": height_observation.sequence,
                "quality": height_observation.quality,
                "evidence": height_observation.evidence,
            }
        return receipt

    async def set_linkage(self, control, requested):
        from .installed import reading

        channel = self.rack.channels[control]
        ident, client = channel.device, channel.client
        lease = (await client.leases_acquire([ident], 6000)).lease.lease_id
        try:
            state = await reading(client, ident, "commissioned_state")
            if not state["reference_valid"]:
                raise RuntimeError(f"{control} lacks its commissioned spindle datum.")
            target, achievable = self.linkage_settings.target(control, requested)
            receipt = await self.rack.move(
                control, target - state["absolute_pulses"], reservation=lease
            )
            actual = (await self.observe())[control]
            reached = (
                math.isclose(actual, achievable, abs_tol=1e-6)
                if control == "iris_pct"
                else actual == achievable
            )
            if not reached or (
                control == "beam_path" and not await self.drives_settled()
            ):
                self.unreferenced.add(control)
                raise RuntimeError(
                    f"{control} failed its independent readback. Requested {requested}, observed {actual}."
                )
            receipt["linkage_setting"] = {
                "requested": requested,
                "achievable": achievable,
                "observed": actual,
                "commissioned_coordinate_pulses": target,
            }
            return receipt
        finally:
            await client.leases_release(lease)


@asynccontextmanager
async def rack_instrument(
    directory,
    seed,
    cancel,
    *,
    cassette=False,
    stand="reference",
    loader_sensors=None,
    loader_actuators=None,
    drive_loads=None,
    objective_search=None,
    beam_reference=False,
    calibration_dir=None,
):
    beam_profile = None
    if beam_reference:
        from .beam_reference import BeamReference, ROOT, registration

        if stand != "gemko":
            raise ValueError(
                "The commissioned AX08 fixture belongs to the native Gemko stand."
            )
        beam_profile = registration()
        drive_loads = {**load_profiles(ROOT / "load.json"), **(drive_loads or {})}
    scene = Scene(stand, objective_search, beam_profile)
    async with (
        bench(directory, seed, driven_scene=scene, cassette=cassette) as descriptor,
        Instrument.connect(descriptor) as camera,
        native_rack(
            directory,
            scene,
            cancel,
            loader_sensors=loader_sensors,
            loader_actuators=loader_actuators,
            drive_loads=drive_loads,
        ) as (rack, digest),
    ):
        device = RackInstrument(camera, rack, digest)
        if beam_profile:
            device.beam_reference = BeamReference(
                beam_profile,
                calibration_dir or directory.parent / "calibrations",
                digest,
            )
            device.snap = lambda: device.beam_reference.capture(device)
        yield device


async def survey_on_rack(
    device,
    directory,
    emit,
    *,
    cancel=None,
    calibration_dir=None,
    job=None,
    publish=True,
):
    # The first fixture state is a dark photo port, 40% iris and defocused condenser.
    # The task's decisions use actual exposures and BHMS readbacks.
    memroot = calibration_dir or directory.parent / "calibrations"
    job = job or Job(
        device,
        directory,
        emit,
        cancel,
        Calibration(memroot, await device.fingerprint()),
    )
    initial = await device.observe()
    if initial["beam_path"] != "ocular":
        await adjust(
            job,
            "beam_path",
            "ocular",
            "Measure the camera pedestal with the photo port closed.",
        )
    if initial["brightness_pct"] < 10:
        await adjust(
            job,
            "brightness_pct",
            15,
            "Set a measurable lamp level for the exposure probe.",
        )
    lamp = (await device.observe())["brightness_pct"]
    dark = await job.capture("Check the camera before choosing an optical path.")
    pedestal = float(np.median(dark))
    if pedestal > 400:
        raise RuntimeError("Unexpected light at the initially blocked photo port.")
    await adjust(
        job,
        "beam_path",
        "camera",
        "The photo port is dark. Select the camera detent.",
    )
    await adjust(
        job,
        "condenser_mm",
        0,
        "Return the condenser to its commissioned illumination plane.",
    )
    await adjust(job, "iris_pct", 70, "Set the reference aperture for the ruled slide.")
    low = await job.capture("Measure the dim field against the dark exposure.")
    intensity = float(np.median(low)) - pedestal
    if intensity <= 100:
        raise RuntimeError("Camera path remained dark after the beam-selector move.")
    target = min(72, max(20, lamp * (2600 - pedestal) / intensity))
    await adjust(
        job,
        "brightness_pct",
        target,
        "Set lamp travel from the observed field intensity.",
    )
    bright = await job.capture("Verify illumination from a fresh exposure.")
    if not 1800 < np.median(bright) < 3300:
        raise RuntimeError("Measured brightness is outside the gauge working band.")
    if device.rack.scene.stand == "gemko":
        op = await device.objective(4)
        job.state = await device.observe()
        job.event(
            "move",
            "Select the 4× dry survey objective for an overview.",
            axis="objective",
            operation=op,
        )
        await job.capture("Record the Gemko overview before registering the 10× field.")
    await job.turn(
        "focus_coarse",
        0.02,
        "Acquire a higher focus plane with the coarse knob before the fine scan.",
    )
    job.memory = Calibration(memroot, await device.fingerprint())
    result = await job.run(
        publish=False, measure_magnification=max(device.rack.scene.detents)
    )
    result["drive_backend"] = {
        "implementation": "native USB hub and nine pod controllers over serial PTYs",
        "extent": "AX09 routes through the native loader's separate upstream and auxiliary UARTs.",
        "emulator_sha256": device.digest,
        "axes": AXES,
        "reference_optics": INITIAL,
        "stand": device.rack.scene.stand,
        "dry_objectives": list(device.rack.scene.detents),
    }
    if publish:
        write_json(directory / "measurement.json", result)
        job.event(
            "measurement",
            f"Nine-pod survey measured {result['value']:.2f} ± {result['uncertainty']:.2f} µm.",
            **result,
        )
    return result


def run_rack_job(
    run_dir,
    emit,
    *,
    seed=7,
    cancel=None,
    calibration_dir=None,
    stand="reference",
    drive_loads=None,
):
    directory = Path(run_dir).resolve()

    async def run():
        async with rack_instrument(
            directory, seed, cancel, stand=stand, drive_loads=drive_loads
        ) as device:
            return await survey_on_rack(
                device, directory, emit, cancel=cancel, calibration_dir=calibration_dir
            )

    with acquisition_directory(directory):
        return asyncio.run(run())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--stand", choices=tuple(LENSES), default="reference")
    p.add_argument(
        "--drive-loads",
        type=Path,
        help="Directional load fixture JSON, keyed by AX01–AX09",
    )
    args = p.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    with (args.directory / "events.jsonl").open("x") as f:

        def record(e):
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()

        print(
            json.dumps(
                run_rack_job(
                    args.directory,
                    record,
                    seed=args.seed,
                    stand=args.stand,
                    drive_loads=load_profiles(args.drive_loads)
                    if args.drive_loads
                    else None,
                ),
                indent=2,
                ensure_ascii=False,
            )
        )
