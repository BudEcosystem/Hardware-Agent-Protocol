"""Agent operation through the fitted hub and ToupTek BHMS endpoints."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import hashlib
from importlib import import_module
import json
import math
from pathlib import Path
import re
import secrets
import time

from bhms.client import Client
import numpy as np
from PIL import Image

from triAct.camera.endpoint import DEVICE
from triAct.loader.endpoint import DEVICE as LOADER, SENSOR
from . import objective_registration as objective_reg
from .focus_park import load_survey
from .focus_home import HomeRefused
from .micrometer import Job, JobCancelled
from .micrometer_bench import write_json
from .stand_optics import AXES

# Indices are the TL controller's commanded actuator outputs.
LOADER_OUTPUTS = (
    "Loader outputs off", "Withdrawing the transfer head", "Moving toward the stage",
    "Moving toward the cassette", "Indexing the selected shelf", "Approaching the stage seat",
    "Approaching the selected shelf", "Opening the gripper", "Closing the gripper",
    "Opening the stage clip", "Closing the stage clip", "Opening the cassette gate",
    "Closing the cassette gate", "Holding position",
)

def handoff_witnesses(inventory):
    if inventory.get("pickup_revision") != 1:
        return {}
    bits = inventory["sensors"]
    def endpoints(first, second, high, low):
        a = bool(bits & (1 << SENSOR.index(first)))
        b = bool(bits & (1 << SENSOR.index(second)))
        if a == b:
            return "conflicting" if a else "unconfirmed"
        return high if a else low

    return dict(
        gate=endpoints("gate_closed", "gate_open", "closed", "open"),
        clip=endpoints("clip_closed", "clip_open", "closed", "open"),
        jaw=endpoints("jaw_grip", "jaw_open", "at grip", "open"),
        glass=endpoints("grip_glass", "grip_empty", "between pads", "clear of pads"),
    )


focus_witness = import_module("triAct.firmware.focus-sensor.witness")
FOCUS = "focus-home"


def read_config(path):
    path = Path(path).resolve()
    conf = json.loads(path.read_text())
    if conf.get("format") != 1 or type(conf.get("test_fixture", False)) is not bool:
        raise ValueError("Expected installed instrument profile format 1.")
    for key in (
        "ports",
        "camera_output",
        "camera_endpoint",
        "camera_id",
        "camera_serial",
    ):
        if not isinstance(conf.get(key), str) or not conf[key].strip():
            raise ValueError(f"Missing instrument profile field {key}")
    for key in ("ports", "camera_output"):
        conf[key] = (path.parent / conf[key]).resolve()
    axes = conf.get("axes")
    if not isinstance(axes, dict) or not axes or set(axes) - set(AXES.values()):
        raise ValueError("Configure each installed pod under its AX01–AX09 axis ID.")
    for axis, data in axes.items():
        if not isinstance(data, dict) or not re.fullmatch(
            r"[0-9a-f]{24}", data.get("uid", "")
        ):
            raise ValueError(f"Missing commissioned pod UID for {axis}")
        if type(data.get("boot")) is not int or not 0 < data["boot"] < 0xFFFFFFFF:
            raise ValueError(f"Missing witnessed boot for {axis}")
        if type(data.get("clutch_required", False)) is not bool:
            raise ValueError(f"Specify whether a fitted clutch reader is required for {axis}.")
        ratio = data.get("pulses_per_turn")
        if ratio is not None and (
            type(ratio) not in (int, float) or not math.isfinite(ratio) or not ratio
        ):
            raise ValueError(f"Invalid measured turns ratio for {axis}")
        settings = data.get("settings", {})
        if (
            not isinstance(settings, dict)
            or any(type(v) is not int for v in settings.values())
            or len(set(settings.values())) != len(settings)
        ):
            raise ValueError(
                f"Each named setting on {axis} needs a distinct witnessed pulse position."
            )
    if len({v["uid"] for v in axes.values()}) != len(axes):
        raise ValueError("Two installed axes cannot use the same pod UID.")
    if "loader" in conf:
        loader = conf["loader"]
        if not isinstance(loader, dict) or any(
            not isinstance(loader.get(k), str) or not loader[k]
            for k in ("cassette_id", "registration_id")
        ):
            raise ValueError(
                "The installed loader needs the registered cassette and registration IDs."
            )
        for step in loader.get("park", []):
            if (
                not isinstance(step, dict)
                or step.get("axis") not in axes
                or type(step.get("position")) is not int
            ):
                raise ValueError(
                    "Each transfer park waypoint needs a configured axis and a witnessed pulse position."
                )
    if "focus_reference" in conf:
        ref = conf["focus_reference"]
        if not isinstance(ref, dict) or any(
            not isinstance(ref.get(k), str) or not ref[k].strip()
            for k in (
                "endpoint",
                "uid",
                "boot",
                "scope_id",
                "mount_id",
                "calibration_id",
            )
        ):
            raise ValueError(
                "Supply the focus reader endpoint and its fitted identities."
            )
        if not (
            re.fullmatch(r"[0-9a-f]{16}", ref["uid"])
            and re.fullmatch(r"[0-9a-f]{16}", ref["boot"])
            and int(ref["boot"], 16) > 0
            and re.fullmatch(r"[0-9a-f]{64}", ref["calibration_id"])
        ):
            raise ValueError(
                "Invalid focus reader UID, boot or calibration record hash."
            )
    if "focus_home" in conf:
        if not isinstance(conf["focus_home"], dict):
            raise ValueError("Supply a measured focus homing profile.")
        if (
            "focus_reference" not in conf
            or "loader" not in conf
            or not {"AX01", "AX02", "AX05"} <= axes.keys()
        ):
            raise ValueError(
                "Focus homing requires both focus drives, the turret, a registered loader and the fitted reader."
            )
        survey = conf.get("park_survey")
        if not isinstance(survey, dict) or not isinstance(survey.get("path"), str):
            raise ValueError("Supply the measured park-switch survey and its SHA-256.")
        conf["park_survey"] = load_survey(
            path.parent / survey["path"],
            survey.get("sha256"),
            conf["focus_reference"],
            test_fixture=conf.get("test_fixture", False),
        )
        if any(
            conf["focus_home"].get(k) != conf["park_survey"][other]
            for k, other in (
                ("qualification_id", "qualification_id"),
                ("park_station_id", "station_id"),
            )
        ):
            raise ValueError(
                "Focus homing and the independent park station have different qualifications."
            )
        from .focus_home import validate_home

        validate_home(conf["focus_home"], axes, conf["focus_reference"])
    if "beam_path_check" in conf:
        from .beam_path import profiles as beam_profiles

        if not {"objective_reader", "loader"} <= conf.keys():
            raise ValueError(
                "Register the objective reader and cassette before testing the selector."
            )
        beam_profiles(conf["beam_path_check"], axes)
    if "gauge_standards" in conf:
        from .gauge_measurement import standards

        if not {"slide_identity", "objective_reader", "loader"} <= conf.keys():
            raise ValueError(
                "Gauge measurements require registered slide and barrel readers and a cassette."
            )
        standards(conf["gauge_standards"])
    if "field_optics" in conf:
        from .field_optics import profiles as field_profiles

        if not {"objective_reader", "loader"} <= conf.keys():
            raise ValueError(
                "Register the objective reader and cassette before tuning field optics."
            )
        field_profiles(conf["field_optics"], axes)
    if "illumination" in conf:
        from .illumination import qualified_positions

        if "loader" not in conf:
            raise ValueError(
                "Install the registered loader for witnessed lamp adjustments."
            )
        qualified_positions(conf["illumination"], axes)
    if "camera_focus" in conf:
        from .camera_focus import validate_autofocus

        if not {"focus_reference", "loader"} <= conf.keys():
            raise ValueError(
                "Camera autofocus needs the optical reader and registered loader."
            )
        profiles = conf["camera_focus"]
        if not isinstance(profiles, list):
            profiles = [profiles]
        if not profiles:
            raise ValueError(
                "Register at least one dry objective and slide combination."
            )
        pairs = set()
        for profile in profiles:
            validate_autofocus(profile, axes)
            if "field_travel" in profile:
                corridor = profile["field_travel"]
                if (
                    "focus_home" not in conf or "stage_metrology" not in conf
                    or "objective_reader" not in conf
                    or not conf.get("stage_travel_sha256")
                    or corridor["stage_travel_sha256"] != conf["stage_travel_sha256"]
                    or corridor["park_survey_sha256"] != conf["park_survey"]["survey_sha256"]
                ):
                    raise ValueError("Bind the dry focus corridor to the fitted park, carriage, objective and travel registrations.")
            registered = {
                (profile["dry_objective"], slide) for slide in profile["slide_ids"]
            }
            if registered & pairs:
                raise ValueError(
                    "Each dry objective and slide must select one autofocus profile."
                )
            pairs.update(registered)
        conf["camera_focus"] = profiles
    if "objective_reader" in conf:
        conf["objective_reader"] = objective_reg.read_registration(conf, path.parent)
    if "distal_reader" in conf:
        from .installed_distal import load_config

        conf["distal_reader"] = load_config(conf, path.parent)
    if "stage_landmark" in conf:
        from .stage_registration import validate_stage_landmark

        conf["stage_landmark"] = validate_stage_landmark(conf["stage_landmark"])
    if "stage_metrology" in conf:
        from .stage_metrology import configuration

        conf["stage_metrology"] = configuration(conf, path.parent)
    if "stage_travel_sha256" in conf:
        if not re.fullmatch(r"[a-f0-9]{64}", str(conf["stage_travel_sha256"])) or set(conf.get("stage_metrology", {}).get("rotors", {})) != {"AX03", "AX04"}:
            raise ValueError("Positioning requires a pinned travel qualification and two mounted stage readers.")
    if "loader_dock_sha256" in conf and (
        "stage_travel_sha256" not in conf or not isinstance(conf["loader_dock_sha256"], str)
        or not re.fullmatch(r"[a-f0-9]{64}", conf["loader_dock_sha256"])
    ):
        raise ValueError("Pin an XY dock qualification with its registered stage travel.")
    if "slide_identity" in conf:
        from triAct.loader.identity.console import config

        conf["slide_identity"] = config(conf, path.parent)
    return conf


async def current_observation(client, device, prop):
    deadline = time.monotonic() + 0.35
    obs = (await client.properties_read(device, prop, fresh=True)).observation
    while obs.quality == "stale" and time.monotonic() < deadline:
        await asyncio.sleep(0.005)
        obs = (await client.properties_read(device, prop, fresh=True)).observation
    if obs.quality != "valid" or obs.value is None:
        raise RuntimeError(
            f"No current {device}/{prop} reading (quality {obs.quality}, age {obs.age_ms} ms)"
        )
    return obs


async def reading(client, device, prop):
    return (await current_observation(client, device, prop)).value


class InstalledInstrument:
    def __init__(
        self,
        conf,
        ports,
        camera,
        cancel,
        loader=None,
        focus=None,
        reader_epoch=None,
        identity=None,
        objective_reader=None,
        exposure_limits=None,
        distal=None,
    ):
        self.conf, self.ports, self.camera, self.cancel = conf, ports, camera, cancel
        self.axes = conf["axes"]
        self.metrology = None
        if "stage_metrology" in conf:
            from .stage_metrology import StageMetrology

            self.metrology = StageMetrology(conf["stage_metrology"], conf.get("test_fixture", False))
        self.distal = distal
        self.exposure_limits = exposure_limits
        self.loader = loader
        self.focus, self.reader_epoch = focus, reader_epoch
        self.identity = identity
        self.objective_reader = objective_reader
        self.objective_witness = None
        self.turret_event = lambda row: None
        self.focus_sequence = 0
        self.held_leases = {}
        self.renewal = None
        self.operation_key = None

    async def fingerprint(self):
        settings = dict(
            axes=self.axes,
            camera_id=self.conf["camera_id"],
            serial=self.conf["camera_serial"],
            fit_revision=self.conf.get("fit_revision"),
            fixture=self.conf.get("test_fixture", False),
        )
        if self.distal:
            settings["distal_registration"] = self.distal.cfg["digest"]
        if "stage_landmark" in self.conf:
            settings["stage_landmark"] = self.conf["stage_landmark"]
        if self.metrology:
            cfg = self.metrology.cfg
            settings["stage_metrology"] = {
                name: {k: v for k, v in ref.items() if k not in ("endpoint", "samples", "calibration")}
                for name, ref in [("stage", cfg["stage"]), *cfg["rotors"].items()]
            }
        if "stage_travel_sha256" in self.conf:
            settings["stage_travel_sha256"] = self.conf["stage_travel_sha256"]
        if "loader_dock_sha256" in self.conf:
            settings["loader_dock_sha256"] = self.conf["loader_dock_sha256"]
        if "beam_path_check" in self.conf:
            settings["beam_path_check"] = self.conf["beam_path_check"]
        if "gauge_standards" in self.conf:
            settings["gauge_standards"] = self.conf["gauge_standards"]
        if "field_optics" in self.conf:
            settings["field_optics"] = self.conf["field_optics"]
        if "illumination" in self.conf:
            settings["illumination"] = self.conf["illumination"]
        if self.objective_reader is not None:
            settings["objective_registration"] = self.objective_reader.cfg["digest"]
        if self.identity is not None:
            settings["slide_identity"] = self.conf["slide_identity"]["digest"]
        if self.focus is not None:
            settings["focus_reference"] = {
                k: v for k, v in self.conf["focus_reference"].items() if k != "endpoint"
            }
            if "focus_home" in self.conf:
                settings.update(
                    focus_home=self.conf["focus_home"],
                    park_survey=self.conf["park_survey"],
                )
            if "camera_focus" in self.conf:
                settings["camera_focus"] = self.conf["camera_focus"]
        return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()

    async def observe_focus(self, *, challenge=None, park=False):
        if self.focus is None:
            raise ValueError("This instrument profile has no fitted focus reader.")
        ref = self.conf["focus_reference"]
        nonce = challenge or secrets.token_hex(16)
        action = "observe_park" if park else "observe"
        op = (
            await self.focus.actions_invoke(
                FOCUS, action, {"challenge": nonce}, operation_key=nonce, wait_ms=100
            )
        ).operation
        while not op.settled:
            op = (await self.focus.operations_wait(op.operation_id, 100)).operation
        if op.state != "completed":
            raise ValueError(
                f"Focus reader could not acquire a new observation: {op.error}"
            )
        obs = op.result
        if (obs["scope_id"], obs["mount_id"]) != (ref["scope_id"], ref["mount_id"]):
            raise ValueError("The optical flag belongs to a different stand or mount.")
        try:
            focus_witness.consume(
                obs,
                challenge=nonce,
                uid=ref["uid"],
                boot=ref["boot"],
                reader_epoch=self.reader_epoch,
                calibration_id=ref["calibration_id"],
                after_sequence=self.focus_sequence,
            )
        except focus_witness.WitnessError as exc:
            raise ValueError(
                f"Focus evidence refused ({obs['health']}): {exc}"
            ) from exc
        self.focus_sequence = obs["sequence"]
        return dict(
            id=op.operation_id,
            device=FOCUS,
            action=action,
            effect=op.effect,
            result=obs,
        )

    async def observe_focus_park(self, challenge, axes):
        survey = self.conf.get("park_survey")
        if not survey or time.time() >= survey["expires_utc"]:
            raise ValueError("The independent focus park survey is absent or expired.")
        op = await self.observe_focus(challenge=challenge, park=True)
        obs = op["result"]
        if obs["park_state"] == "invalid":
            raise ValueError(
                f"Independent focus park switch failed its electrical challenge: {obs['contact_phases']}"
            )
        return dict(
            **survey,
            source="independent-station",
            axes=axes,
            scope_id=obs["scope_id"],
            mount_id=obs["mount_id"],
            challenge=obs["challenge"],
            host_boot_id=obs["host_boot_id"],
            issued_monotonic_ns=obs["issued_monotonic_ns"],
            received_monotonic_ns=obs["received_monotonic_ns"],
            valid_until_monotonic_ns=obs["valid_until_monotonic_ns"],
            in_band=obs["park_state"] == "inside",
            operation=op,
        )

    def check_homing_leases(self):
        if self.renewal is not None and self.renewal.done():
            self.renewal.result()
            raise RuntimeError("Focus reservation renewal stopped.")

    @asynccontextmanager
    async def held_homing_leases(self, include_camera=False):
        if not self.loader:
            raise ValueError("Homing requires a registered stage park.")
        async with self.held_motion_leases(include_camera=include_camera):
            yield

    @asynccontextmanager
    async def held_motion_leases(self, *, include_camera=False):
        if self.held_leases:
            raise ValueError("Instrument motion is already reserved.")
        devices = [self.ports[axis] for axis in sorted(self.ports)]
        if self.loader:
            devices.append((LOADER, self.loader))
        if include_camera:
            devices.append((DEVICE, self.camera))
        async with AsyncExitStack() as stack:
            leases = {}
            for name, client in devices:
                lease = (await client.leases_acquire([name], 6000)).lease.lease_id
                stack.push_async_callback(client.leases_release, lease)
                leases[name] = lease

            async def renew():
                while True:
                    await asyncio.gather(
                        *(
                            client.leases_renew(leases[name], 6000)
                            for name, client in devices
                        )
                    )
                    await asyncio.sleep(1.5)

            self.held_leases = leases
            self.renewal = asyncio.create_task(renew())
            try:
                yield
                self.check_homing_leases()
            finally:
                task, self.renewal = self.renewal, None
                self.held_leases = {}
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def focus_interlocks(self):
        self.check_homing_leases()
        ident, client = self.ports["AX01"]
        limits = await reading(client, ident, "focus_interlocks")
        if limits["evidence"] != (
            "simulated" if self.conf.get("test_fixture") else "measured"
        ):
            raise RuntimeError(
                "Carrier hard-limit evidence differs from the configured stand."
            )
        return limits

    async def axis_state(self, axis):
        device, client = self.ports[axis]
        obs = await current_observation(client, device, "commissioned_state")
        state = obs.value
        if state.get("clutch_required") or (self.distal and axis in ("AX07", "AX08")):
            state = {
                **state,
                "gateway_epoch": obs.epoch,
                "gateway_sequence": obs.sequence,
            }
        cfg = self.axes[axis]
        expected = "simulated" if self.conf.get("test_fixture") else "measured"
        if (state["axis"], state["uid"], state["boot"], state["encoder_evidence"]) != (
            axis,
            cfg["uid"],
            cfg["boot"],
            expected,
        ):
            raise RuntimeError(
                f"{axis} identity, boot or evidence differs from the fitted instrument profile"
            )
        from .manual_control import checked_spindle
        state = checked_spindle(state, required=cfg.get("clutch_required", False))
        return state

    async def seated_objective(self, spindle=None):
        joint = self.objective_reader
        if joint is None:
            raise ValueError(
                "Independent optical barrel and seat registration is required"
            )
        try:
            self.objective_witness = await joint.check(
                spindle or await self.axis_state("AX05")
            )
        except BaseException:
            self.objective_witness = None
            raise
        return self.objective_witness

    async def observe(self, *, inspect_distal=False):
        fitted_axes = {"AX07", "AX08"} if self.distal else set()
        spindles = {
            axis: await self.axis_state(axis)
            for axis in self.ports
            if axis not in fitted_axes
        }
        current = await reading(self.camera, DEVICE, "connection")
        settings = {}
        distal = {}
        if self.distal:
            from .installed_distal import CONTROLS

            for control, (axis, _) in CONTROLS.items():
                w = await self.distal.inspect(self, control)
                distal[control] = w
                if w.get("gateway_state") is not None:
                    spindles[axis] = w["gateway_state"]
                if w["eligible"]:
                    settings[control] = w["registered_setting"]
                elif not inspect_distal and (
                    w.get("errors")
                    or w["status"]
                    in (
                        "gateway_unavailable",
                        "reference_invalid",
                        "observation_unavailable",
                        "outside_hard_range",
                        "operation_in_progress",
                    )
                ):
                    raise ValueError(w["reason"])
        for control, axis in AXES.items():
            if (
                axis == "AX05"
                or control in distal
                or axis not in spindles
                or not spindles[axis]["reference_valid"]
            ):
                continue
            for val, count in self.axes[axis].get("settings", {}).items():
                if count == spindles[axis]["absolute_pulses"]:
                    settings[control] = val
        optical = {"status": "unregistered"}
        if self.objective_reader is not None:
            try:
                w = await self.seated_objective(spindles["AX05"])
            except ValueError:
                optical = self.objective_reader.status()
            else:
                optical = self.objective_reader.summary(w)
                settings["objective"] = w["objective"][:-1]
        return dict(
            objective_reader=optical,
            spindles=spindles,
            camera_connection=current,
            camera_serial=self.conf["camera_serial"],
            referenced_settings=settings,
            **({"distal_reader": distal} if self.distal else {}),
        )

    async def inventory(self):
        state = await reading(self.loader, LOADER, "inventory")
        cfg = self.conf["loader"]
        if (
            state["cassette_id"] != cfg["cassette_id"]
            or state["registration_id"] != cfg["registration_id"]
            or state["sensor_evidence"]
            != (
                "simulated"
                if self.conf.get("test_fixture")
                else "controller-reported sensors"
            )
        ):
            raise RuntimeError("The loader registration or sensor evidence changed.")
        return dict(state, tick=state["revision"])

    async def loader_dock(self, *, require=False):
        if self.loader is None:
            raise ValueError("Connect the registered loader to inspect its XY dock.")
        pin = self.conf.get("loader_dock_sha256")
        if require and not pin:
            raise ValueError(
                "The instrument needs a registered carriage dock before transferring a slide."
            )
        dock = (
            await current_observation(self.loader, LOADER, "dock_registration")
        ).value
        expected = "fixture" if self.conf.get("test_fixture") else "hardware"
        matched = bool(
            pin
            and dock.get("required") is True
            and dock.get("qualified") is True
            and dock.get("receipt_sha256") == pin
            and dock.get("source") == expected
        )
        if require and not matched:
            raise ValueError("The loader and instrument disagree about the required XY docking qualification.")
        return {**dock, "matches_installation": matched}

    async def operate(self, client, ident, lease, action, args, key, monitor=None, *, poll_ms=100):
        if self.cancel():
            raise HomeRefused("Stopped before instrument dispatch.")
        try:
            op = (
                await client.actions_invoke(
                    ident, action, args, operation_key=key, lease_id=lease, wait_ms=0
                )
            ).operation
            next_renew = time.monotonic() + 2
            while not op.settled:
                if self.cancel():
                    raise JobCancelled("Stopping the active instrument operation.")
                if time.monotonic() >= next_renew:
                    await client.leases_renew(lease, 6000)
                    next_renew = time.monotonic() + 2
                if monitor:
                    await monitor()
                op = (await client.operations_wait(op.operation_id, poll_ms)).operation
        except BaseException:
            await client.stop(
                "Instrument link or operation interrupted",
                device_ids=[ident],
                wait_ms=2500,
            )
            raise
        if op.state != "completed":
            if op.effect == "none":
                raise HomeRefused(f"{ident} refused {action} before motion: {op.error}")
            raise RuntimeError(f"{ident} {action} ended {op.state}: {op.error}")
        return op

    async def require_clear_carriage(self):
        if self.loader is not None:
            carriage = await self.inventory()
            clear = all(
                carriage["sensors"] & (1 << SENSOR.index(bit))
                for bit in (
                    "x_clear",
                    "jaw_open",
                    "grip_empty",
                    "clip_closed",
                    "gate_closed",
                )
            )
            if not clear or carriage["uncertain"] or carriage["action"]:
                raise ValueError(
                    "Loader custody or carriage clearance prevents spindle motion."
                )

    async def motor_leg(self, axis, current, pulses, lease, key, *, frame_guard=None):
        ident, client = self.ports[axis]
        action = "trim_relative" if abs(pulses) < 5 else "move_relative"

        async def monitor_reservation():
            self.check_homing_leases()
            if frame_guard:
                try:
                    await frame_guard()
                except Exception as exc:
                    raise RuntimeError(f"{axis} frame-bound move lost its stationary witness: {exc}") from exc

        op = await self.operate(
            client,
            ident,
            lease,
            action,
            {"pulses": pulses},
            key,
            monitor_reservation if self.held_leases else None,
            **({"poll_ms": 15} if frame_guard else {}),
        )
        try:
            after = await self.axis_state(axis)
            if frame_guard:
                await monitor_reservation()
            if (
                op.result["absolute_pulses"] != current + pulses
                or op.result.get("hub_port") != axis
                or op.result["motor_permit"]
                or not 0 <= op.result["vm_off_mv"] < 1000
                or not after["reference_valid"]
                or after["motor_permit"]
                or not 0 <= after["vm_mv"] < 1000
                or after["absolute_pulses"] != current + pulses
                or after["encoder_edges"] != op.result["encoder_edges"]
            ):
                raise RuntimeError(
                    f"{axis} position or motor release disagrees with the receipt"
                )
        except BaseException:
            await client.stop(
                "Installed microscope motion interrupted",
                device_ids=[ident],
                wait_ms=2500,
            )
            raise
        return dict(
            id=op.operation_id,
            device=ident,
            pod_axis=axis,
            action=action,
            arguments={"pulses": pulses},
            effect=op.effect,
            result=op.result,
        ), after

    async def seek_objective(self, initial, before, target, lease, key):
        from .turret_seek import arrival_key, dry_route, find_seat, journey_receipt
        from uuid import uuid4

        joint = self.objective_reader
        if not 0 <= before.get("continuity_epoch", -1) < 0xFFFFFFFF:
            raise ValueError(
                "Optical search requires a fresh OR1 electrical continuity witness."
            )
        settings = joint.record["axis"]["settings"]
        radius = joint.record["axis"]["seek_radius_pulses"]
        start = before["objective"][:-1]
        route = dry_route(settings, start, target, radius)
        ident, client = self.ports["AX05"]
        for stop in route:
            if (
                not initial["lower"]
                <= settings[stop] - radius
                < settings[stop] + radius
                <= initial["upper"]
            ):
                raise ValueError(
                    "Qualified AX05 travel does not cover the complete optical search band."
                )
        if not route:
            if self.cancel():
                raise JobCancelled("Objective verification stopped before completion.")
            return dict(
                objective_witness=before,
                device=ident,
                pod_axis="AX05",
                action="read_spindle",
                effect="none",
                result=initial,
            )
        await self.require_clear_carriage()
        state, previous, source, motions = initial, before, start, []
        moves = []
        group = key or self.operation_key or uuid4().hex
        started = False
        async with AsyncExitStack() as reserved:
            loader_lease = None
            if self.loader and LOADER not in self.held_leases:
                loader_lease = (
                    await self.loader.leases_acquire([LOADER], 6000)
                ).lease.lease_id
                reserved.push_async_callback(self.loader.leases_release, loader_lease)

            async def leg(delta, n):
                nonlocal state, motion, previous
                self.check_homing_leases()
                await client.leases_renew(lease, 6000)
                if loader_lease:
                    await self.loader.leases_renew(loader_lease, 6000)
                await self.require_clear_carriage()
                prior = previous
                previous = await objective_reg.probe(joint.conn, joint.record, prior)
                if (
                    previous["objective"] != prior["objective"]
                    or previous["seat_epoch"] != prior["seat_epoch"]
                ):
                    raise RuntimeError(
                        "The turret changed while motor power was off between search steps."
                    )
                motion, state = await self.motor_leg(
                    "AX05",
                    state["absolute_pulses"],
                    delta,
                    lease,
                    f"{group}-{stop}-{n}",
                )
                moves.append(motion)
                return motion

            async def optical():
                nonlocal previous
                previous = await objective_reg.probe(joint.conn, joint.record, previous)
                return (
                    previous["objective"][:-1]
                    if previous["state"] == "seated"
                    else None
                ), previous

            try:
                motion = None
                for stop in route:
                    origin = state["absolute_pulses"]
                    direction = 1 if settings[stop] > origin else -1
                    joint.begin(
                        stop,
                        command={
                            "operation_key": group,
                            "before": previous,
                            "target": stop,
                        },
                    )
                    started = True
                    landing = await find_seat(
                        station=stop,
                        origin=source,
                        origin_center=settings[source],
                        position=origin,
                        center=settings[stop],
                        radius=radius,
                        lower=initial["lower"],
                        upper=initial["upper"],
                        max_move=initial["max_move"],
                        learned=joint.state.get("arrivals", {}).get(
                            arrival_key(stop, direction)
                        ),
                        move=leg,
                        probe=optical,
                        event=getattr(self, "turret_event", lambda row: None),
                    )
                    self.check_homing_leases()
                    if self.cancel():
                        raise JobCancelled(
                            "Objective indexing stopped before final optical confirmation."
                        )
                    previous = await joint.check(
                        state,
                        landing=True,
                        candidate=landing.pop("witness"),
                        direction=landing["direction"],
                        cancelled=self.cancel,
                    )
                    self.objective_witness = previous
                    motions.append(landing)
                    source = stop
                return journey_receipt(
                    group,
                    initial,
                    moves,
                    motions,
                    {"before": before, "after": previous, **joint.summary(previous)},
                )

            except BaseException as exc:
                if started:
                    detail = {
                        "prior_observation": previous,
                        "last_released_move": motion,
                        "rejected_observation": getattr(exc, "observation", None),
                        "kind": getattr(exc, "kind", type(exc).__name__),
                    }
                    joint.quarantine(
                        f"Objective search ended without confirmed landing: {exc}",
                        detail,
                    )
                    self.objective_witness = None
                raise

    async def move(self, axis, *, pulses=None, target=None, key=None, home_check=None, frame_guard=None,
                   frame_step_limit=None, released_step=None):
        if axis not in self.ports:
            raise ValueError(f"{axis} has no installed commissioning record.")
        if axis in ("AX03", "AX04"):
            from .field_focus import has_field_travel, require_field_travel_park
            if has_field_travel(self):
                if not self.held_leases:
                    async with self.held_motion_leases():
                        return await self.move(
                            axis, pulses=pulses, target=target, key=key, home_check=home_check,
                            frame_guard=frame_guard, frame_step_limit=frame_step_limit,
                            released_step=released_step,
                        )
                prior_guard = frame_guard

                async def check_park():
                    if prior_guard:
                        await prior_guard()
                    await require_field_travel_park(self)

                frame_guard = check_park
        if self.distal and axis in ("AX07", "AX08"):
            control = "iris_pct" if axis == "AX07" else "beam_path"
            name = next(
                (k for k, n in self.axes[axis]["settings"].items() if n == target), None
            )
            if pulses is not None or name is None:
                raise ValueError(
                    f"{axis} requires an optically registered named setting."
                )
            return await self.distal.set(
                self, control, name, key or self.operation_key, home_check
            )
        ident, client = self.ports[axis]
        self.check_homing_leases()
        held = self.held_leases.get(ident)
        lease = held or (await client.leases_acquire([ident], 6000)).lease.lease_id
        predispatch = True
        try:
            state = await self.axis_state(axis)
            if not state["reference_valid"]:
                raise ValueError(
                    f"{axis} lost its witnessed reference. Inspect the stand and re-establish the datum."
                )
            current = state["absolute_pulses"]
            if target is not None:
                pulses = target - current
            seat_before = None
            if axis == "AX05":
                names = {
                    p: name for name, p in self.axes[axis].get("settings", {}).items()
                }
                if current + pulses not in names:
                    raise ValueError(
                        "AX05 must resolve to an optically registered dry detent"
                    )
                seat_before = await self.seated_objective(state)
                if "seek_radius_pulses" in self.objective_reader.record["axis"]:
                    return await self.seek_objective(
                        state, seat_before, names[current + pulses], lease, key
                    )
            if not pulses:
                return dict(
                    **({"objective_witness": seat_before} if seat_before else {}),
                    device=ident,
                    pod_axis=axis,
                    action="read_spindle",
                    effect="none",
                    result=state,
                )
            if (
                abs(pulses) > state["max_move"]
                or not state["lower"] <= current + pulses <= state["upper"]
            ):
                raise ValueError(
                    f"{axis} move is outside its commissioned travel or per-move limit."
                )
            await self.require_clear_carriage()
            focus_before = None
            if self.focus is not None and axis in ("AX01", "AX02"):
                focus_before = await self.observe_focus(
                    park=bool(getattr(home_check, "require_park", False))
                )
            if home_check is not None:
                home_check(state, focus_before)
            if frame_guard:
                await frame_guard()

            if seat_before:
                self.objective_reader.begin(
                    names[current + pulses],
                    command={
                        "operation_key": key or self.operation_key,
                        "pulses": pulses,
                        "before": seat_before,
                    },
                )
            predispatch = False
            group = key or self.operation_key
            if frame_step_limit and abs(pulses) > frame_step_limit:
                # Only one train can exist downstream. A low polling rate or a
                # stalled host cannot authorize the next train by implication.
                segments = []
                after = state
                remaining = pulses
                try:
                    while remaining:
                        count = min(abs(remaining), frame_step_limit) * (1 if remaining > 0 else -1)
                        if segments:
                            await frame_guard()
                        part, after = await self.motor_leg(
                            axis, after["absolute_pulses"], count, lease,
                            f"{group}-stage-{len(segments) + 1}", frame_guard=frame_guard,
                        )
                        segments.append(part)
                        remaining -= count
                        if released_step:
                            released_step(part, remaining)
                except Exception as exc:
                    if segments:
                        raise RuntimeError(
                            f"{axis} completed {len(segments)} released trains before the "
                            f"stage operation stopped. Re-observe the stand: {exc}"
                        ) from exc
                    raise
                last = segments[-1]
                delta = sum(p["result"]["delta_edges"] for p in segments)
                if delta != state["encoder_sign"] * (after["encoder_edges"] - state["encoder_edges"]):
                    raise RuntimeError("Released stage readings disagree with the total encoder change.")
                effects = {p["effect"] for p in segments}
                effect = next(iter(effects)) if len(effects) == 1 else "unverified"
                if "unknown" in effects:
                    effect = "unknown"
                motion = dict(
                    id=f"stage-{group}", operation_key=group, device=ident, pod_axis=axis,
                    action="move_from_stage_frame", arguments={"pulses": pulses},
                    effect=effect,
                    result={**last["result"], "delta_edges": delta},
                    segments=segments,
                    child_operation_ids=[p["id"] for p in segments],
                )
            else:
                motion, after = await self.motor_leg(
                    axis, current, pulses, lease, group,
                    **({"frame_guard": frame_guard} if frame_guard else {})
                )
            if seat_before is not None:
                self.objective_reader.save(
                    {**self.objective_reader.state, "gateway_receipt": motion}
                )
                seat_after = await self.objective_reader.check(after, landing=True)
                self.objective_witness = seat_after
                motion["objective_identity"] = {
                    "before": seat_before,
                    "after": seat_after,
                    **self.objective_reader.summary(seat_after),
                }
            if focus_before is not None:
                motion["focus_before"] = focus_before
            return motion
        except BaseException as exc:
            if axis == "AX05" and not predispatch:
                self.objective_reader.quarantine(f"Unconfirmed objective motion: {exc}")
                self.objective_witness = None
            if predispatch and home_check is not None:
                raise HomeRefused(str(exc)) from exc
            raise
        finally:
            if not held:
                await client.leases_release(lease)

    async def turn(self, control, turns):
        axis = AXES[control]
        ratio = self.axes.get(axis, {}).get("pulses_per_turn")
        if ratio is None:
            raise ValueError(f"{axis} has no fitted pulses-per-turn calibration.")
        pulses = round(turns * ratio)
        if not pulses:
            raise ValueError("The requested turn is below one half microstep.")
        return await self.move(axis, pulses=pulses)

    async def set_optic(self, control, value):
        axis = AXES[control]
        settings = self.axes.get(axis, {}).get("settings", {})
        key = (
            value
            if isinstance(value, str)
            else str(value)
            if type(value) is int
            else str(value).removesuffix(".0")
        )
        if key not in settings:
            raise ValueError(
                f"{control} has no witnessed position for {value}. Available: {', '.join(settings) or 'none'}"
            )
        return await self.move(axis, target=settings[key])

    async def objective(self, magnification):
        return await self.set_optic("objective", magnification)


@asynccontextmanager
async def installed_instrument(conf, cancel, cassette=False):
    addresses = json.loads(conf["ports"].read_text())
    async with AsyncExitStack() as stack:
        ports = {}
        for axis in conf["axes"]:
            device = "triact-" + axis.lower()
            client = await stack.enter_async_context(
                await Client.connect(addresses[device], strict=True)
            )
            ports[axis] = (device, client)
        camera = await stack.enter_async_context(
            await Client.connect(conf["camera_endpoint"], strict=True)
        )
        desc = (await camera.devices_describe(DEVICE)).description
        if (
            not desc.identity
            or desc.identity.serial_number != conf["camera_serial"]
            or await reading(camera, DEVICE, "camera_id") != conf["camera_id"]
        ):
            raise RuntimeError(
                "The camera service identity disagrees with the instrument profile."
            )
        loader = None
        if cassette or "loader" in conf:
            if LOADER not in addresses:
                raise RuntimeError(
                    "The configured hub is not serving its registered loader."
                )
            loader = await stack.enter_async_context(
                await Client.connect(addresses[LOADER], strict=True)
            )
        focus = reader_epoch = None
        if ref := conf.get("focus_reference"):
            focus = await stack.enter_async_context(
                await Client.connect(ref["endpoint"], strict=True)
            )
            focus_desc = (await focus.devices_describe(FOCUS)).description
            if (
                not focus_desc.identity
                or focus_desc.identity.serial_number != ref["uid"]
            ):
                raise RuntimeError(
                    "Focus reader identity differs from the fitted instrument profile."
                )
            reader_epoch = await reading(focus, FOCUS, "service_epoch")
            source = await reading(focus, FOCUS, "transport_source")
            if source != ("fixture" if conf.get("test_fixture") else "hardware-usb"):
                raise RuntimeError(
                    "Focus reader USB or fixture provenance differs from the instrument profile."
                )
        identity = None
        if cfg := conf.get("slide_identity"):
            from triAct.loader.identity.console import connect

            identity = await connect(stack, cfg)
        joint = None
        if cfg := conf.get("objective_reader"):
            reader = await objective_reg.connect(
                stack, cfg["endpoint"], cfg["record"]["uid"], cfg["record"]["source"]
            )
            joint = objective_reg.ObjectiveSeat(cfg, reader)
            stack.callback(joint.lock.close)
        exposure_limits = None
        if (
            "capture_at_exposure" in desc.actions
            and "exposure_limits" in desc.properties
        ):
            exposure_limits = await reading(camera, DEVICE, "exposure_limits")
            if (
                not isinstance(exposure_limits, dict)
                or not all(
                    type(exposure_limits.get(k)) is int
                    for k in ("min_us", "max_us", "default_us")
                )
                or not 0
                < exposure_limits["min_us"]
                <= exposure_limits["default_us"]
                <= exposure_limits["max_us"]
            ):
                raise ValueError(
                    "The selected camera supplied invalid exposure limits."
                )
        distal = None
        if cfg := conf.get("distal_reader"):
            from .installed_distal import DistalReader

            distal = await DistalReader.connect(stack, cfg)
        yield InstalledInstrument(
            conf,
            ports,
            camera,
            cancel,
            loader,
            focus,
            reader_epoch,
            identity,
            joint,
            exposure_limits,
            distal,
        )


class InstalledJob(Job):
    def __init__(self, device, directory, emit, cancel, memory):
        super().__init__(device, directory, emit, cancel, memory)
        device.distal_progress = self.distal_progress

    def distal_progress(self, control, target, group, count, motion, before, after):
        axis = motion["pod_axis"]
        pulse = {
            "group": group,
            "axis": axis,
            "control": control,
            "target": target,
            "released_count": count,
            "operation_id": motion["id"],
            "pulses": motion["arguments"]["pulses"],
            "vm_off_mv": motion["result"]["vm_off_mv"],
            "position": after["position"],
            "uncertainty": after["uncertainty"],
            "unit": after["unit"],
            "source": after["source"],
            "registered_setting": after["registered_setting"],
            "motor_pulses": after["motor_pulses"],
            "encoder_edges": after["encoder_edges"],
            "before_sample_sha256": before["sample_sha256"],
            "after_sample_sha256": after["sample_sha256"],
        }
        if control == "iris_pct":
            pulse["observed_pct"] = after["observed_pct"]
        # The other eight axes were last read before the compound operation.
        self.event(
            "control_progress",
            f"{axis} pulse {count} released and observed.",
            state={},
            pod_axis=axis,
            control_progress=pulse,
        )

    async def guard(self, *, inspect_distal=False):
        if self.cancel():
            raise JobCancelled("Installed session stopped at a command boundary.")
        self.state = await self.device.observe(inspect_distal=inspect_distal)

    async def turn(self, knob, rev, reason):
        op = await self.device.turn(knob, rev)
        await self.guard()
        self.event("move", reason, axis=knob, revolutions=rev, operation=op)

    async def transfer(self, direction, slide, slot, expected, reason):
        device = self.device
        dock = await device.loader_dock(require=True) if device.metrology else None
        before = await device.inventory()
        loading = direction == "load"
        if (
            before["uncertain"]
            or before["revision"] != expected
            or before["registered_slots"][slot - 1] != slide
            or (before["slots"][slot - 1], before["stage"])
            != ((slide, "") if loading else ("", slide))
        ):
            raise ValueError(
                "Cassette revision or registered custody disagrees. Read a fresh inventory."
            )
        if not before["sensors"] & (1 << SENSOR.index("stage_safe")):
            for i, step in enumerate(device.conf["loader"].get("park", [])):
                op = await device.move(
                    step["axis"],
                    target=step["position"],
                    key=f"{device.operation_key}-park-{i}",
                )
                await self.guard()
                self.event(
                    "move",
                    "Position the optics at the commissioned transfer datum.",
                    axis=step["axis"],
                    operation=op,
                )
            parked = await device.inventory()
            if not parked["sensors"] & (1 << SENSOR.index("stage_safe")):
                raise ValueError("The independent stage clearance input is low.")
        lease = (await device.loader.leases_acquire([LOADER], 6000)).lease.lease_id
        last = None

        async def monitor():
            nonlocal last
            seen = await device.inventory()
            phase = (seen["phase"], seen["action"])
            witnesses = handoff_witnesses(seen)
            if (phase, witnesses) != last:
                self.event(
                    "status",
                    (LOADER_OUTPUTS[phase[1]] if 0 <= phase[1] < len(LOADER_OUTPUTS)
                     else f"Loader output {phase[1]}") + ".",
                    loader_phase=dict(
                        phase=phase[0], action=phase[1], sensors=seen["sensors"], **witnesses
                    ),
                    loader=seen,
                    slide_id=slide,
                    slot_number=slot,
                    phase=direction,
                )
                last = (phase, witnesses)

        try:
            args = dict(
                direction=direction,
                slide_id=slide,
                slot=slot,
                expected_revision=expected,
            )
            if dock is not None:
                args["dock_sha256"] = dock["receipt_sha256"]
            op = await device.operate(
                device.loader,
                LOADER,
                lease,
                "transfer_slide",
                args,
                device.operation_key,
                monitor,
            )
            state = await device.inventory()
            slots = before["slots"].copy()
            slots[slot - 1] = "" if loading else slide
            r = op.result
            if (
                r["operation"] != op.operation_id
                or r["controller_boot"] != before["controller_boot"]
                or not r["reported_landed"]
                or not r["rail_off"]
                or state["uncertain"]
                or state["registered_slots"] != before["registered_slots"]
                or state["slots"] != slots
                or state["stage"] != (slide if loading else "")
                or state["revision"] != r["revision"]
                or r["revision"] <= expected
                or r["direction"] != direction
                or r["slide_id"] != slide
                or r["slot"] != slot
                or (
                    dock is not None
                    and (
                        r.get("dock_sha256") != dock["receipt_sha256"]
                        or len(set(r.get("dock_samples", []))) != 3
                    )
                )
            ):
                raise RuntimeError(
                    "Loader receipt disagrees with terminal custody or branch release."
                )
            dock_images = []
            if dock is not None:
                from triAct.stage_datum.observation import retain_stage_archive

                for sample in r["dock_samples"]:
                    archive = await asyncio.to_thread(
                        retain_stage_archive,
                        self.dir,
                        device.metrology.cfg["stage"]["samples"],
                        sample,
                    )
                    dock_images.append(archive)
            self.event(
                "move",
                reason,
                axis="loader",
                slide_id=slide,
                slot_number=slot,
                phase=direction,
                loader=state,
                dock_images=dock_images,
                operation=dict(
                    id=op.operation_id,
                    device=LOADER,
                    action="transfer_slide",
                    arguments=args,
                    result=r,
                    effect=op.effect,
                ),
            )
        finally:
            await device.loader.leases_release(lease)

    async def capture_stage_reference(self, reason, *, exposure_us=None):
        async with self.device.held_homing_leases(include_camera=True):
            return await self.capture(
                reason, stage_reference=True, exposure_us=exposure_us
            )

    async def move_from_stage_frame(self, axis, pulses, frame):
        """Compare the accepted stage pose and custody under the same leases used for the move."""
        from .stage_registration import stage_custody, stage_scope
        from .focus_home import compact, idle

        if axis not in ("AX03", "AX04") or not frame.get("stage_reference"):
            raise ValueError(
                "Choose a stage axis and a completed stationary stage exposure."
            )
        device = self.device
        async with device.held_homing_leases(include_camera=True):
            await self.guard()
            current = await stage_scope(self)
            identity = frame["objective_identity"]
            seat = identity["after"]

            def lens_matches(witness):
                return (
                    witness
                    and device.objective_reader.cfg["digest"]
                    == identity["registration"]
                    and device.objective_reader.summary(witness)["barrel_id"]
                    == identity["barrel_id"]
                    and all(
                        witness[k] == seat[k]
                        for k in (
                            "uid",
                            "boot",
                            "objective",
                            "service_epoch",
                            "seat_epoch",
                        )
                    )
                )

            if current != frame["stage_reference"] or not lens_matches(
                device.objective_witness
            ):
                raise ValueError(
                    "The current stage, slide or optics differ from the requested frame."
                )

            async def check_distal():
                if device.distal:
                    from .installed_distal import same_rest

                    previous = frame.get("distal_reference", {}).get("after", {})
                    live = await device.distal.capture_witnesses(device, "camera")
                    if set(previous) != set(live) or any(
                        not same_rest(previous[k], now)
                        or previous[k]["service_epoch"] != now["service_epoch"]
                        or previous[k]["sequence"] >= now["sequence"]
                        for k, now in live.items()
                    ):
                        raise ValueError(
                            "Factory iris or selector differs from the exposure."
                        )
                    device.distal.require_current(live)

            orthogonal = "AX04" if axis == "AX03" else "AX03"
            peers = [a for a in current["spindles"] if a not in (axis, orthogonal)]
            check_times = []

            async def same_stationary(a):
                state = await device.axis_state(a)
                if (
                    not state["reference_valid"]
                    or compact(state) != current["spindles"][a]
                ):
                    raise ValueError(f"Stationary {a} no longer matches the exposure.")
                idle(state)
                return state

            async def check_stationary():
                device.check_homing_leases()
                # The active axis has its own MCU supervision. Do not wait on its
                # commissioned-state move lock while monitoring the other axes.
                await same_stationary(orthogonal)
                stationary, inventory = await asyncio.gather(
                    asyncio.gather(*(same_stationary(a) for a in peers)),
                    device.inventory(),
                )
                if stage_custody(inventory) != current["custody"]:
                    raise ValueError("Glass custody or loader contacts changed.")
                if not lens_matches(
                    await device.seated_objective(stationary[peers.index("AX05")])
                ):
                    raise ValueError("The objective left its photographed seat.")
                check_times.append(time.monotonic())

            def check_axis(state, _):
                if compact(state) != current["spindles"][axis]:
                    raise ValueError("The spindle changed after the stage-frame check.")

            # The driver is wired for eight microsteps/full step. Bound the
            # outstanding command to one motor full step for a guarded peer.
            step_limit = 8 if any(
                "clutch_epoch" in current["spindles"][a] for a in (orthogonal, *peers)
            ) else None

            def released_step(part, remaining):
                self.event(
                    "control_progress", f"{axis} released with {remaining:+d} pulses left.",
                    state={}, pod_axis=axis, stage_segment=dict(
                        operation_id=part["id"], pulses=part["arguments"]["pulses"],
                        absolute_pulses=part["result"]["absolute_pulses"],
                        vm_off_mv=part["result"]["vm_off_mv"], remaining_pulses=remaining,
                    ),
                )

            await check_distal()
            motion = await device.move(
                axis, pulses=pulses, home_check=check_axis, frame_guard=check_stationary,
                frame_step_limit=step_limit, released_step=released_step,
            )
            try:
                await check_distal()
            except Exception as exc:
                raise RuntimeError(
                    f"{axis} moved and released, but the post-move optical witness failed: {exc}"
                ) from exc
            motion["frame_guard"] = dict(
                frame_id=frame["sensor"]["frame_id"],
                source_sha256=frame["sensor"]["sha256"],
                stationary_axes=sorted([orthogonal, *peers]),
                max_pulses_per_train=min(abs(pulses), step_limit or abs(pulses)),
                checks=len(check_times),
                max_interval_ms=round(
                    1000
                    * max(
                        (b - a for a, b in zip(check_times, check_times[1:])), default=0
                    ),
                    2,
                ),
            )
            return motion

    async def capture(
        self,
        reason,
        *,
        key=None,
        stage_reference=False,
        selector_probe=None,
        exposure_us=None,
        at_position=None,
        before_exposure=None,
    ):
        device = self.device
        if (device.distal or at_position) and not device.held_leases:
            async with device.held_motion_leases(include_camera=True):
                return await self.capture(
                    reason,
                    key=key,
                    stage_reference=stage_reference,
                    selector_probe=selector_probe,
                    exposure_us=exposure_us,
                    at_position=at_position,
                    before_exposure=before_exposure,
                )
        if exposure_us is not None:
            bounds = device.exposure_limits
            if not bounds:
                raise ValueError(
                    "The installed camera service does not advertise a verified manual exposure action."
                )
            if (
                type(exposure_us) is not int
                or not bounds["min_us"] <= exposure_us <= bounds["max_us"]
            ):
                raise ValueError(
                    f"Choose an exposure between {bounds['min_us']} and {bounds['max_us']} µs on this camera."
                )
        if selector_probe is not None and (
            not stage_reference or selector_probe not in ("ocular", "camera")
        ):
            raise ValueError(
                "A selector probe requires a stationary exposure at its explicit registered detent."
            )
        if device.objective_reader is None:
            raise ValueError(
                "Camera capture requires independent optical barrel and seat registration"
            )
        async with AsyncExitStack() as stack:
            leases = {}
            for ident, client in (device.ports["AX05"], (DEVICE, device.camera)):
                lease = device.held_leases.get(ident)
                if not lease:
                    lease = (await client.leases_acquire([ident], 6000)).lease.lease_id
                    stack.push_async_callback(client.leases_release, lease)
                leases[ident] = lease

            renewal_task = None

            async def renew():
                if renewal_task is not None and renewal_task.done():
                    renewal_task.result()
                    raise RuntimeError("Camera reservation renewal stopped.")
                for ident, client in (device.ports["AX05"], (DEVICE, device.camera)):
                    await client.leases_renew(leases[ident], 6000)

            if device.distal and DEVICE not in device.held_leases:

                async def refresh_camera():
                    while True:
                        await renew()
                        await asyncio.sleep(1.5)

                renewal_task = asyncio.create_task(refresh_camera())

                async def finish_refresh():
                    renewal_task.cancel()
                    await asyncio.gather(renewal_task, return_exceptions=True)

                stack.push_async_callback(finish_refresh)
            return await self._capture(
                reason,
                key,
                stage_reference,
                leases[DEVICE],
                renew,
                selector_probe,
                exposure_us,
                at_position,
                before_exposure,
            )

    async def _capture(
        self,
        reason,
        key,
        stage_reference,
        camera_lease,
        renew,
        selector_probe,
        exposure_us,
        at_position=None,
        before_exposure=None,
    ):
        await self.guard()
        device = self.device
        seat_before = device.objective_witness
        if seat_before is None:
            raise ValueError(
                "Camera capture refused by independent objective quarantine"
            )
        if stage_reference or at_position:
            from .stage_registration import stage_scope

            before = await stage_scope(self, beam_path=selector_probe or "camera", passive_xy=bool(at_position))
        if at_position:
            from .stage_position import waypoint_measurement
            located_before = await waypoint_measurement(self, at_position[1])
        from .camera_focus import timestamp
        from triAct.camera.owner import advanced

        action = "capture" if exposure_us is None else "capture_at_exposure"
        distal_before = None
        if device.distal:
            distal_before = await device.distal.capture_witnesses(
                device, selector_probe or ("camera" if stage_reference or at_position else None)
            )
            device.check_homing_leases()
            await renew()
        if before_exposure is not None:
            # Take time-limited focus/carriage evidence after the slower setup reads.
            await before_exposure()
        if device.distal:
            device.distal.require_current(distal_before)
        acquisition_start = time.time()
        op = (
            await device.camera.actions_invoke(
                DEVICE,
                action,
                {} if exposure_us is None else {"exposure_us": exposure_us},
                operation_key=key or device.operation_key,
                lease_id=camera_lease,
                wait_ms=0,
            )
        ).operation
        next_renew = time.monotonic() + 2
        while not op.settled:
            if time.monotonic() >= next_renew:
                await renew()
                next_renew = time.monotonic() + 2
            if self.cancel():
                raise JobCancelled(
                    "Capture interrupted. Camera-side acquisition may finish."
                )
            op = (await device.camera.operations_wait(op.operation_id, 150)).operation
        if op.state != "completed":
            raise RuntimeError(f"Camera acquisition ended {op.state}: {op.error}")
        acquisition_end = time.time()
        record = op.result
        fid = record["frame_id"]
        if not re.fullmatch("[0-9a-f]{32}", fid) or fid in self.frame_ids:
            raise RuntimeError("Camera returned an invalid or repeated frame identity.")
        source = device.conf["camera_output"] / "frames" / fid
        meta = json.loads((source / "frame.json").read_text())
        if (
            any(meta.get(k) != v for k, v in record.items())
            or meta["serial"] != device.conf["camera_serial"]
            or meta["operation_id"] != op.operation_id
            or meta["raw"] != f"frames/{fid}/sensor.raw"
            or meta["camera_id"] != device.conf["camera_id"]
            or meta["metadata"] != f"frames/{fid}/frame.json"
            or not acquisition_start
            <= timestamp(meta["request_utc"])
            <= timestamp(meta["pull_utc"])
            <= acquisition_end
            or (meta["sequence"], meta["device_timestamp_us"]) == (None, None)
            or not advanced(
                (meta["barrier_sequence"], meta["barrier_device_timestamp_us"]),
                (meta["sequence"], meta["device_timestamp_us"]),
            )
        ):
            raise RuntimeError("Camera metadata did not match its acquisition receipt.")
        if exposure_us is not None:
            trial = meta.get("exposure_trial", {})
            initial, used, restored = (
                trial.get(k, {}) for k in ("initial", "requested", "restored")
            )
            witnesses = (initial, used, restored)
            if not all(witnesses):
                raise RuntimeError(
                    "Camera did not provide all three exposure-setting witnesses."
                )
            stamps = [(w["sequence"], w["device_timestamp_us"]) for w in witnesses]
            default_us = device.exposure_limits["default_us"]
            if (
                meta["requested_exposure_us"] != exposure_us
                or meta["exposure_source"] != "frame_info"
                or meta["default_exposure_us"] != default_us
                or initial["configured_exposure_us"] != default_us
                or restored["configured_exposure_us"] != default_us
                or used["configured_exposure_us"] != exposure_us
                or meta["restored_exposure_us"] != restored["frame_exposure_us"]
                or meta["configured_exposure_us"] != used["configured_exposure_us"]
                or meta["exposure_us"] != used["frame_exposure_us"]
                or stamps[1] != (meta["sequence"], meta["device_timestamp_us"])
                or initial["real_exposure_us"] != restored["real_exposure_us"]
                or not all(
                    w["frame_exposure_us"] == w["real_exposure_us"] > 0
                    for w in witnesses
                )
                or not all(
                    advanced(
                        (w["barrier_sequence"], w["barrier_device_timestamp_us"]), stamp
                    )
                    for w, stamp in zip(witnesses, stamps)
                )
                or not advanced(stamps[0], stamps[1])
                or not advanced(stamps[1], stamps[2])
            ):
                raise RuntimeError(
                    "Manual exposure or default restoration differs from the camera receipt."
                )
        data = (source / "sensor.raw").read_bytes()
        bits, height, width = meta["valid_bits"], meta["height"], meta["width"]
        if (
            bits not in (8, 10, 12, 14, 16)
            or meta["byte_order"] not in ("big", "little")
            or meta["storage_bits"] != (8 if bits == 8 else 16)
            or meta["row_padding_bytes"] != 0
            or len(data) != width * height * (meta["storage_bits"] // 8)
            or hashlib.sha256(data).hexdigest() != record["sha256"]
        ):
            raise RuntimeError(
                "Raw camera payload differs from the declared layout or SHA-256."
            )
        distal_pair = None
        if device.distal:
            from .installed_distal import same_rest

            distal_after = None
            try:
                distal_after = await device.distal.capture_witnesses(
                    device, selector_probe or ("camera" if stage_reference or at_position else None)
                )
                device.check_homing_leases()
                if any(
                    not same_rest(v, distal_after[k])
                    or v["service_epoch"] != distal_after[k]["service_epoch"]
                    or v["sequence"] >= distal_after[k]["sequence"]
                    for k, v in distal_before.items()
                ):
                    raise ValueError(
                        "Distal selector/iris changed during the exposure."
                    )
            except Exception as exc:
                write_json(
                    self.dir / "quarantine" / (fid + ".json"),
                    dict(
                        frame_id=fid,
                        camera_operation_id=op.operation_id,
                        pixel_sha256=record["sha256"],
                        before=distal_before,
                        after=distal_after,
                        reason=str(exc),
                        state={"status": "quarantined"},
                    ),
                )
                raise ValueError(
                    "Camera exposure quarantined after an invalid distal witness."
                ) from exc
            distal_pair = dict(
                before=distal_before,
                after=distal_after,
                registration_sha256=device.distal.cfg["digest"],
                camera_operation_id=op.operation_id,
                frame_id=fid,
                pixel_sha256=record["sha256"],
            )
        joint = device.objective_reader
        try:
            await self.guard()
            seat_after = device.objective_witness
            rejection = joint.status()["reason"]
        except Exception as exc:
            # Retain the SDK artifact identity even if a different stand
            # service disappeared before the post-exposure sample.
            seat_after = None
            rejection = str(exc)
        if (
            seat_after is None
            or any(
                seat_before[k] != seat_after[k]
                for k in ("uid", "boot", "seat_epoch", "objective", "service_epoch")
            )
            or seat_after["seq"] <= seat_before["seq"]
        ):
            refused = {
                "frame_id": fid,
                "operation_id": op.operation_id,
                "pixel_sha256": record["sha256"],
                "registration": joint.cfg["digest"],
                "before": seat_before,
                "after": seat_after,
                "reason": rejection or "Optical seat changed during camera integration",
                "state": joint.state,
            }
            if distal_pair:
                refused["distal_reference"] = distal_pair
            if stage_reference or at_position:
                refused["stage_before"] = before
            if at_position:
                refused["position_key"] = at_position[0]
                refused["carriage_before"] = located_before
            if selector_probe is not None:
                refused["selector_probe"] = selector_probe
            write_json(self.dir / "quarantine" / (fid + ".json"), refused)
            raise ValueError(
                "Camera exposure quarantined after unconfirmed optical barrel or seat"
            )
        association = {
            "registration": joint.cfg["digest"],
            "barrel_id": joint.summary(seat_after)["barrel_id"],
            "frame_id": fid,
            "camera_operation_id": op.operation_id,
            "pixel_sha256": record["sha256"],
            "before": seat_before,
            "after": seat_after,
        }
        extra = {"objective_identity": association}
        if device.distal:
            extra["distal_reference"] = distal_pair
        if stage_reference or at_position:
            after_scope = None
            located_after = None
            try:
                if at_position:
                    located_after = await waypoint_measurement(self, at_position[1])
                    if (
                        located_after["stage"]["finished_monotonic_ns"]
                        > located_before["valid_until_monotonic_ns"]
                    ):
                        raise ValueError(
                            "The exposure exceeded the qualified stationary observation interval."
                        )
                    if math.dist(located_before["xy_mm"], located_after["xy_mm"]) > (
                        located_before["radius_mm"] + located_after["radius_mm"]
                    ):
                        raise ValueError(
                            "The carriage measurements disagree across the specimen exposure."
                        )
                    await self.guard()
                after_scope = await stage_scope(
                    self,
                    beam_path=selector_probe or "camera",
                    passive_xy=bool(at_position),
                )
                if before != after_scope:
                    raise ValueError(
                        "Slide custody or spindle state changed during the stage reference exposure."
                    )
            except Exception as exc:
                write_json(
                    self.dir / "quarantine" / (fid + ".json"),
                    dict(
                        frame_id=fid,
                        operation_id=op.operation_id,
                        pixel_sha256=record["sha256"],
                        selector_probe=selector_probe,
                        stage_before=before,
                        stage_after=after_scope,
                        **(
                            dict(
                                position_key=at_position[0],
                                carriage_before=located_before,
                                carriage_after=located_after,
                            )
                            if at_position
                            else {}
                        ),
                        objective_identity=association,
                        reason=str(exc),
                        state={"status": "quarantined"},
                    ),
                )
                raise RuntimeError(
                    ("Selector" if selector_probe is not None else "Stationary")
                    + " exposure quarantined after a change in optics, spindle or slide custody."
                ) from exc
            if stage_reference:
                extra["stage_reference"] = before
            if at_position:
                extra["carriage_location"] = dict(
                    position_key=at_position[0],
                    travel_sha256=at_position[1]["travel_sha256"],
                    target_mm=at_position[1]["target_mm"],
                    tolerance_mm=at_position[1]["radial_tolerance_mm"],
                    scope=before,
                    before=located_before,
                    after=located_after,
                )
        dtype = (
            "u1" if bits == 8 else ("<u2" if meta["byte_order"] == "little" else ">u2")
        )
        if device.distal:
            device.check_homing_leases()
            await renew()
        pixels = np.frombuffer(data, dtype=dtype).reshape(height, width)
        raw = Path("raw") / (fid + ".npy")
        self.frame = f"frames/{fid}.png"
        (self.dir / "raw").mkdir(exist_ok=True)
        (self.dir / "frames").mkdir(exist_ok=True)
        np.save(self.dir / raw, pixels, allow_pickle=False)
        if selector_probe is not None:
            extra["selector_probe"] = selector_probe
        record_meta = {**meta, "objective_identity": association}
        if stage_reference:
            record_meta["stage_reference"] = before
        if at_position:
            record_meta["carriage_location"] = extra["carriage_location"]
        if selector_probe is not None:
            record_meta["selector_probe"] = selector_probe
        write_json(self.dir / "raw" / (fid + ".json"), record_meta)
        preview = Image.fromarray(
            np.rint(pixels.astype(np.float32) * (255 / (2**bits - 1)))
            .clip(0, 255)
            .astype(np.uint8)
        )
        preview.thumbnail((1600, 1600))
        preview.save(self.dir / self.frame)
        self.frame_ids.add(fid)
        self.event(
            "frame",
            reason,
            frame=self.frame,
            frame_id=fid,
            raw_frame=raw.as_posix(),
            pixel_sha256=record["sha256"],
            width=width,
            height=height,
            sensor=meta,
            operation=dict(
                id=op.operation_id, device=DEVICE, action=action, effect=op.effect
            ),
            **extra,
        )
        return dict(frame=self.frame, raw_frame=raw.as_posix(), sensor=meta, **extra)
