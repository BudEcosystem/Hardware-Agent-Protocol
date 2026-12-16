"""Run a local BHMS bench whose next action comes from an external agent."""

import asyncio
import hashlib
import math
from pathlib import Path
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
from .agent_memory import AgentMemory
import queue
import re
import threading


class ControlConflict(ValueError):
    """The command cannot be applied in this session state."""


class UnknownEffect(RuntimeError):
    """A dispatched action failed before it could return verified state."""


@dataclass
class Command:
    key: str
    args: dict
    reply: Future


class AgentControl:
    def __init__(self, journal=None):
        self.journal = journal
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.commands = {}
        self.closed = False

    def submit(self, key, args):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError(
                "Supply a stable command key of 1 to 96 letters, digits, underscores or dashes."
            )
        with self.lock:
            command = self.commands.get(key)
            if command is None:
                if self.closed:
                    raise ControlConflict("The session has ended.")
                command = Command(key, args, Future())
                if self.journal is not None:
                    self.journal.accept(key, args)
                self.commands[key] = command
                self.queue.put(command)
            elif command.args != args:
                raise ControlConflict(
                    "This key already identifies a different command."
                )
        try:
            return command.reply.result(timeout=20)
        except TimeoutError:
            raise ControlConflict(
                "Command pending. Retry the same key and arguments."
            ) from None

    def close(self, detail=None):
        with self.lock:
            self.closed = True
            # A waiting request can enter the queue in the interval between 'finish'
            # and the worker releasing ownership. Its operation must never be sent.
            for cmd in self.commands.values():
                if not cmd.reply.done():
                    cmd.reply.set_exception(
                        ControlConflict(
                            detail or "Session closed before command completion."
                        )
                    )

    def evidence(self, keys):
        refs = []
        with self.lock:
            for key in keys:
                cmd = self.commands.get(key)
                if (
                    cmd is None
                    or not cmd.reply.done()
                    or cmd.reply.exception() is not None
                    or cmd.args["action"] in ("remember", "recall", "finish")
                ):
                    raise ValueError(
                        f"Choose a completed observation or movement from this run as evidence: {key}"
                    )
                reply = cmd.reply.result()
                ref = dict(command_key=key, action=cmd.args["action"], seq=reply["seq"])
                for field in ("frame", "raw_frame", "pixel_sha256"):
                    if field in reply:
                        ref[field] = reply[field]
                if reply.get("operation", {}).get("id"):
                    ref["operation_id"] = reply["operation"]["id"]
                if "specimen_annotation" in reply:
                    ref["specimen_annotation"] = reply["specimen_annotation"]
                if field := reply.get("metric_field"):
                    ref["metric_field"] = {k: field[k] for k in (
                        "status", "sources", "xy_mm", "uncertainty_mm", "travel_sha256", "score", "marks"
                    )}
                    if "matched" in field:
                        ref["metric_field"].update(matched=field["matched"], reference_sources=field["reference_sources"])
                if hand := reply.get("handwheel"):
                    ref["handwheel"] = {k: hand[k] for k in ("axis", "uid", "boot", "evidence", "initial", "final", "epoch_changed")}
                if datum := reply.get("stage_datum"):
                    ref["stage_datum"] = {k: datum[k] for k in ("axis", "x_mm", "y_mm", "uncertainty_mm", "phase_index", "archive")}
                if waypoint := reply.get("stage_position"):
                    ref["stage_position"] = {k:waypoint[k] for k in ("travel_sha256","target_mm","measured_xy_mm","uncertainty_mm","error_mm")}
                    ref["stage_position"]["sample_sha256"] = waypoint["final"]["sample_sha256"]
                if frame_pose := reply.get("carriage_location"):
                    ref["carriage_location"] = {k:frame_pose[k] for k in ("travel_sha256","position_key","target_mm")}
                    ref["carriage_location"]["sample_sha256"] = frame_pose["after"]["stage"]["sample_sha256"]
                if location := reply.get("passive_location"):
                    ref["passive_location"] = {k: location[k] for k in ("slide", "field_offset_xy_px", "original_sha256", "stage", "samples")}
                if image := reply.get("control_image"):
                    ref["control_image"] = {
                        k: image[k]
                        for k in (
                            "control",
                            "operation_id",
                            "file",
                            "sha256",
                            "sample_sha256",
                            "source",
                        )
                    }
                if cmd.args["action"] == "read" and (
                    distal := reply.get("state", {}).get("distal_reader")
                ):
                    fields = (
                        "status",
                        "eligible",
                        "reason",
                        "registered_setting",
                        "position",
                        "uncertainty",
                        "unit",
                        "source",
                        "operation_id",
                        "sample_sha256",
                        "registration_sha256",
                        "calibration_id",
                        "mount_id",
                        "motor_pulses",
                        "encoder_edges",
                        "gateway_epoch",
                    )
                    ref["distal_reader"] = {
                        name: {k: w[k] for k in fields if k in w}
                        for name, w in distal.items()
                    }
                if home := reply.get("focus_home_receipt", {}).get("datum"):
                    ref["operation_id"] = home["optical"]["operation_id"]
                    ref["focus_spindles"] = home["spindles"]
                if focused := reply.get("autofocus_receipt"):
                    ref["best_frame"] = focused["best_frame"]
                    ref["best_position_pulses"] = focused["best_position_pulses"]
                optical = reply.get("objective_identity") or reply.get(
                    "operation", {}
                ).get("objective_identity")
                if optical:
                    witness = optical.get("witness") or optical["after"]
                    ref["objective_identity"] = {
                        "barrel_id": optical["barrel_id"],
                        "registration": optical["registration"],
                        "uid": witness["uid"],
                        "boot": witness["boot"],
                        "seat_epoch": witness["seat_epoch"],
                        "observation_id": witness["id"],
                    }
                if identity := reply.get("slide_identity"):
                    ref.update(
                        slide_uid=identity["slide_uid"],
                        slot_alias=identity["slot_alias"],
                        source_slot=identity["source_slot"],
                        source_images=identity["source_images"],
                    )
                if gauge := reply.get("gauge_measurement"):
                    ref.update(
                        slide_uid=gauge["label"]["slide_uid"],
                        standard=gauge["standard"],
                        status=gauge["status"],
                        assessment=gauge["assessment"],
                        samples=[
                            {
                                k: sample[k]
                                for k in (
                                    "frame",
                                    "raw_frame",
                                    "sha256",
                                    "operation_id",
                                )
                            }
                            for sample in gauge["samples"]
                        ],
                    )
                if stage := reply.get("stage_result"):
                    ref.update(
                        status=stage["status"],
                        source=stage["source"],
                        error_px=stage["error_px"],
                    )
                location = reply.get("stage_location") or reply.get(
                    "stage_plan", {}
                ).get("specimen_recovery")
                if location:
                    ref["stage_landmark"] = {
                        "landmark": location["landmark"],
                        "field_offset_xy_px": location["field_offset_xy_px"],
                        "qualified_bounds_pulses": location["qualified_bounds_pulses"],
                        "source_frames": [s["sha256"] for s in location["samples"]],
                    }
                refs.append(ref)
        return refs

    def completed(self, key, action):
        with self.lock:
            cmd = self.commands.get(key)
            if (
                cmd is None
                or cmd.args["action"]
                not in ((action,) if isinstance(action, str) else action)
                or not cmd.reply.done()
                or cmd.reply.exception() is not None
            ):
                raise ValueError(
                    f"Choose a completed {action} command from this run: {key}"
                )
            return cmd.reply.result()

    def stage_frames(self, keys):
        return [self.completed(key, "stage_frame") for key in keys]


def validate(args):
    action = args.get("action")
    fields = {
        "read": set(),
        "measure_stage_datum": set(),
        "read_stage_workspace": set(),
        "read_loader_dock": set(),
        "inspect_metric_field": {"frame_keys", "minimum_drop"},
        "position_stage": {"x_mm","y_mm","tolerance_mm"},
        "observe_handwheel": {"axis", "duration_ms"},
        "read_control_image": {"control", "index"},
        "annotate_specimen": {"frame_key", "frame_id", "source_sha256", "points"},
        "focus_read": set(),
        "read_slide_identity": set(),
        "read_objective_identity": set(),
        "find_and_load_slide": {"slide_uid"},
        "home_focus": set(),
        "autofocus": set(),
        "park_field_focus": set(),
        "capture": set(),
        "capture_at_exposure": {"exposure_us"},
        "stage_frame": set(),
        "tune_field_optics": set(),
        "measure_gauge": {"identity_key"},
        "verify_beam_path": set(),
        "adjust_illumination": {"target_fraction", "tolerance_fraction"},
        "calibrate_stage": {"frame_keys"},
        "locate_stage_landmark": {"registration_run", "registration_key", "frame_key"},
        "photograph_stage_landmark": {"registration_run", "registration_key"},
        "verify_stage_shift": {"plan_key", "observed_frame_key"},
        "plan_stage_shift": {
            "registration_run",
            "registration_key",
            "frame_keys",
            "delta_x_px",
            "delta_y_px",
        },
        "finish": set(),
        "jog": {"axis", "revolutions"},
        "objective": {"magnification"},
        "optic": {"control", "value"},
        "inventory": set(),
        "transfer": {"direction", "slide_id", "slot_number", "expected_tick"},
        "drive": {"axis", "pulses"},
        "remember": {"topic", "note", "evidence_keys"},
        "recall": {"topic"},
    }
    fields["recover_stage_shift"] = fields["plan_stage_shift"]
    if action == "observe_handwheel" and (
        not isinstance(args.get("axis"), str) or not re.fullmatch(r"AX0[1-9]", args["axis"])
        or type(args.get("duration_ms")) is not int or not 100 <= args["duration_ms"] <= 15000
    ):
        raise ValueError("Select an installed axis and a handwheel observation between 100 and 15,000 ms.")
    if not isinstance(action, str) or action not in fields:
        raise ValueError("Unknown microscope command.")
    optional = {"exposure_us"} if action == "stage_frame" else set()
    if action == "drive":
        optional = {"from_frame_key"}
    if action == "capture":
        optional = {"at_stage_key"}
        if "at_stage_key" in args and (
            not isinstance(args["at_stage_key"], str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", args["at_stage_key"])
        ):
            raise ValueError("Choose a completed waypoint from this run.")
    if action == "measure_stage_datum":
        optional = {"axis"}
        if "axis" in args and args["axis"] not in ("AX03", "AX04"):
            raise ValueError("Choose X (AX03) or Y (AX04) to include a rotor measurement.")
    if action == "inspect_metric_field":
        from .field_review import validate_request
        optional = {"reference_key", "box"}
        validate_request(args)
    if action == "position_stage" and (
        any(
            type(args.get(k)) not in (int, float) or not math.isfinite(args[k])
            for k in ("x_mm", "y_mm", "tolerance_mm")
        )
        or args["tolerance_mm"] <= 0
    ):
        raise ValueError("Supply a finite X/Y target in millimetres and a positive radial tolerance.")
    if set(args) - {"action", "reason"} - optional != fields[action]:
        raise ValueError("Unexpected or missing command arguments.")
    reason = args.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ValueError(
            "Provide a short, user-visible reason for this command (1–500 characters)."
        )
    if action == "annotate_specimen":
        from .specimen_region import check_points

        if (not isinstance(args["frame_key"], str) or not 1 <= len(args["frame_key"]) <= 180
                or not isinstance(args["frame_id"], str) or not re.fullmatch(r"[a-f0-9]{32}", args["frame_id"])
                or not isinstance(args["source_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", args["source_sha256"])):
            raise ValueError("Supply a completed camera key, frame ID and original pixel digest.")
        check_points(args["points"])
    if action == "read_control_image" and (
        args["control"] not in ("iris_pct", "beam_path")
        or type(args["index"]) is not int
        or args["index"] not in (1, 2)
    ):
        raise ValueError("Choose a fitted iris or beam selector and image 1 or 2.")
    if "exposure_us" in args and (
        type(args["exposure_us"]) is not int
        or not 0 < args["exposure_us"] <= 0xFFFFFFFF
    ):
        raise ValueError("Supply a positive integer exposure time in microseconds.")
    if action == "measure_gauge" and (
        not isinstance(args["identity_key"], str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", args["identity_key"])
    ):
        raise ValueError(
            "Supply the command key of a completed optical slide read or search in this session."
        )
    if action == "find_and_load_slide":
        from triAct.loader.identity.codes import payload

        payload(args["slide_uid"])
    if action in ("remember", "recall"):
        topic = args["topic"]
        if (
            not isinstance(topic, str)
            or len(topic) > 96
            or (action == "remember" and not topic.strip())
        ):
            raise ValueError("Choose an observation topic of up to 96 characters.")
    frame_counts = {
        "calibrate_stage": 6,
        "plan_stage_shift": 2,
        "recover_stage_shift": 5,
    }
    if action in frame_counts:
        keys = args["frame_keys"]
        count = frame_counts[action]
        if (
            not isinstance(keys, list)
            or len(keys) != count
            or not all(
                isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,96}", k)
                for k in keys
            )
            or len(set(keys)) != count
        ):
            raise ValueError(
                f"Supply {count} distinct stage reference exposure keys in acquisition order."
            )
    if action == "locate_stage_landmark" and not (
        isinstance(args["frame_key"], str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,96}", args["frame_key"])
    ):
        raise ValueError(
            "Supply the key of a completed stationary stage reference exposure."
        )
    if action in ("plan_stage_shift", "recover_stage_shift", "locate_stage_landmark", "photograph_stage_landmark"):
        if (
            not isinstance(args["registration_run"], str)
            or not re.fullmatch(
                r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", args["registration_run"]
            )
            or not isinstance(args["registration_key"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", args["registration_key"])
            or (
                action not in ("locate_stage_landmark", "photograph_stage_landmark")
                and not all(
                    type(args[k]) in (int, float) and -100000 <= args[k] <= 100000
                    for k in ("delta_x_px", "delta_y_px")
                )
            )
        ):
            raise ValueError(
                "Specify a saved registration and finite native-pixel displacements."
            )
    if action == "verify_stage_shift" and not all(
        isinstance(args[k], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,96}", args[k])
        for k in ("plan_key", "observed_frame_key")
    ):
        raise ValueError(
            "Supply the keys of the plan and subsequent reference exposure."
        )
    if action == "remember":
        keys = args["evidence_keys"]
        if (
            not isinstance(args["note"], str)
            or not 1 <= len(args["note"].strip()) <= 1000
        ):
            raise ValueError("Describe the observation in up to 1,000 characters.")
        if (
            not isinstance(keys, list)
            or not 1 <= len(keys) <= 8
            or not all(isinstance(k, str) for k in keys)
            or len(set(keys)) != len(keys)
        ):
            raise ValueError("Reference one to eight distinct completed command keys.")
    if action == "drive":
        if "from_frame_key" in args and (args["axis"] not in ("AX03", "AX04")
                or not isinstance(args["from_frame_key"], str)
                or not 1 <= len(args["from_frame_key"]) <= 180):
            raise ValueError("A witnessed stage move requires an X/Y axis and a capture_stage_reference key.")
        if not isinstance(args["axis"], str) or not re.fullmatch(
            "AX0[1-9]", args["axis"]
        ):
            raise ValueError("Select an installed axis from AX01 through AX09.")
        if type(args["pulses"]) is not int or not 1 <= abs(args["pulses"]) <= 1500:
            raise ValueError(
                "Choose a nonzero signed pulse count within the fitted axis limit."
            )
    if action == "jog":
        if args["axis"] not in (
            "focus_fine",
            "focus_coarse",
            "stage_x_knob",
            "stage_y_knob",
        ):
            raise ValueError("Unknown knob for the reference bench.")
        if (
            type(args["revolutions"]) not in (int, float)
            or not 0 < abs(args["revolutions"]) <= 0.75
        ):
            raise ValueError("Choose a finite, nonzero move of up to 0.75 revolution.")
    if action == "objective" and (
        type(args["magnification"]) is not int
        or args["magnification"] not in (4, 10, 20, 40)
    ):
        raise ValueError("Select a commissioned dry objective.")
    if action == "adjust_illumination":
        from .illumination import target_range

        target_range(args["target_fraction"], args["tolerance_fraction"])
    if action == "transfer":
        if args["direction"] not in ("load", "return"):
            raise ValueError("Choose load or return.")
        if type(args["slot_number"]) is not int or not 1 <= args["slot_number"] <= 6:
            raise ValueError("Choose a cassette slot from 1 to 6.")
        if type(args["expected_tick"]) is not int or args["expected_tick"] < 0:
            raise ValueError("Use the nonnegative cursor from a fresh inventory.")
        if (
            not isinstance(args["slide_id"], str)
            or not 1 <= len(args["slide_id"]) <= 96
        ):
            raise ValueError("Provide the registered slide identity.")
    if action == "optic":
        if args["control"] not in (
            "brightness_pct",
            "iris_pct",
            "beam_path",
            "condenser_mm",
        ):
            raise ValueError("Unknown optical control.")
        value = args["value"]
        if args["control"] == "beam_path":
            if value not in ("ocular", "camera"):
                raise ValueError("Select the camera or ocular path.")
        elif type(value) not in (int, float):
            raise ValueError("The chosen optical control requires a numeric value.")


def run_agent_job(
    directory,
    emit,
    *,
    seed,
    cancel,
    calibration_dir,
    control,
    goal,
    backend="twin",
    stand="reference",
    cassette=False,
    installed_config=None,
    beam_reference=False,
):
    from .micrometer import Calibration, Job, JobCancelled
    from .micrometer_bench import bench, Instrument, write_json
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def instrument():
        if backend == "installed":
            from .installed import installed_instrument

            async with installed_instrument(
                installed_config, cancel, cassette=cassette
            ) as device:
                yield device
            return
        if cassette:
            from .rack_cassette import cassette_instrument

            async with cassette_instrument(
                directory,
                seed,
                cancel,
                stand=stand,
                beam_reference=beam_reference,
                calibration_dir=calibration_dir,
            ) as (
                device,
                _,
            ):
                yield device
            return
        if backend == "firmware":
            from .rack_survey import rack_instrument

            async with rack_instrument(
                directory,
                seed,
                cancel,
                stand=stand,
                beam_reference=beam_reference,
                calibration_dir=calibration_dir,
            ) as device:
                yield device
            return
        async with (
            bench(directory, seed) as descriptor,
            Instrument.connect(descriptor) as device,
        ):
            yield device

    async def main():
        async with instrument() as device:
            recorded = []
            command_key = None

            def publish(event):
                if command_key is not None:
                    event = dict(event, command_key=command_key)
                    if event.get("control_progress", {}).get("released_count") == 1:
                        event["reason"] = cmd.args["reason"]
                recorded[:] = [event]
                emit(event)

            fingerprint = await device.fingerprint()
            if backend == "installed":
                from .installed import InstalledJob

                job = InstalledJob(device, directory, publish, cancel, None)
            else:
                memory = Calibration(calibration_dir, fingerprint)
                job = Job(device, directory, publish, cancel, memory)
                job.record = memory.read()
            notes = AgentMemory(
                calibration_dir,
                f"{backend}/{fingerprint}/{job.record.get('generation', 0)}",
            )
            if backend == "installed":
                await job.guard(inspect_distal=True)
            else:
                await job.guard()
            if cassette:
                from .cassette import loader_state
                from .rack_cassette import transfer_slide

                async def inventory():
                    if backend == "installed":
                        return await device.inventory()
                    return await loader_state(device.camera)

                initial = await inventory()
                registered = initial.get("registered_slots", initial["slots"])

            job.event(
                "status",
                "External agent connected to the configured instrument services."
                if backend == "installed"
                else "External agent connected to the simulated reference bench.",
                goal=goal,
                backend=backend,
                **({"loader": initial} if cassette else {}),
            )
            while not cancel():
                try:
                    cmd = await asyncio.to_thread(control.queue.get, True, 0.2)
                except queue.Empty:
                    continue
                if control.journal is not None:
                    control.journal.dispatched(cmd.key)
                try:
                    command_key = cmd.key
                    if cmd.args["action"] in (
                        "annotate_specimen",
                        "inspect_metric_field",
                        "read_stage_workspace",
                        "read_loader_dock",
                    ):
                        if backend != "installed":
                            raise ValueError(
                                "This operation requires an installed instrument session."
                            )
                        job.state = {}
                    elif (
                        backend == "installed"
                        and cmd.args["action"] == "read_control_image"
                    ):
                        if cancel():
                            raise JobCancelled(
                                "Installed session stopped before the camera observation."
                            )
                        job.state = {}
                    elif backend == "installed" and cmd.args["action"] in (
                        "read",
                        "remember",
                        "recall",
                        "finish",
                    ):
                        await job.guard(inspect_distal=True)
                    elif backend == "installed" and cmd.args["action"] in ("observe_handwheel", "measure_stage_datum", "position_stage"):
                        job.state = {}
                    else:
                        await job.guard()
                    if backend == "installed":
                        device.operation_key = hashlib.sha256(
                            f"{directory.name}/{cmd.key}".encode()
                        ).hexdigest()
                    args = cmd.args
                    action, reason = args["action"], args["reason"]
                    if action in ("inventory", "transfer") and not cassette:
                        raise ValueError(
                            "Open a cassette session to operate the slide loader."
                        )
                    if action == "read":
                        job.event(
                            "status",
                            reason,
                            evidence="Fresh BHMS instrument readback.",
                            **(
                                {
                                    "commissioned_axes": device.axes,
                                    "camera_exposure_limits": device.exposure_limits,
                                }
                                if backend == "installed"
                                else {}
                            ),
                        )
                    elif action == "position_stage":
                        if backend != "installed":
                            raise ValueError("A fitted stage with independent metric readers is required.")
                        from .stage_position import position_stage
                        waypoint = await position_stage(job, args["x_mm"], args["y_mm"], args["tolerance_mm"])
                        job.event("observation", reason, stage_position=waypoint)
                    elif action == "read_stage_workspace":
                        from .stage_position import stage_workspace

                        job.event(
                            "observation",
                            reason,
                            stage_workspace=await stage_workspace(device),
                        )
                    elif action == "read_loader_dock":
                        job.event(
                            "observation",
                            reason,
                            loader_dock=await device.loader_dock(),
                        )
                    elif action == "inspect_metric_field":
                        from .field_review import inspect

                        frames = [
                            control.completed(k, "capture") for k in args["frame_keys"]
                        ]
                        reference = []
                        if "reference_key" in args:
                            original = control.completed(
                                args["reference_key"], "inspect_metric_field"
                            )["metric_field"]
                            if (
                                original["status"] != "observed"
                                or not original["marks"]
                                or original["minimum_drop"] != args["minimum_drop"]
                                or original["requested_box"] != args.get("box")
                            ):
                                raise ValueError(
                                    "Choose an observed field with repeatable marks, the same contrast threshold and analysis area."
                                )
                            reference = [
                                control.completed(s["command_key"], "capture")
                                for s in original["sources"]
                            ]
                        review = await asyncio.to_thread(
                            inspect,
                            directory,
                            frames,
                            minimum_drop=args["minimum_drop"],
                            box=args.get("box"),
                            reference_frames=reference,
                        )
                        job.event("observation", reason, metric_field=review)
                    elif action == "measure_stage_datum":
                        if backend != "installed" or not device.metrology:
                            raise ValueError("Enroll the independent carriage reader to measure X/Y from its datum.")
                        from bhms.protocol.errors import BhmsError

                        try:
                            datum = await device.metrology.measure(job, args.get("axis"))
                        except JobCancelled:
                            raise
                        except (BhmsError, RuntimeError, OSError) as exc:
                            raise ValueError(f"Stage metrology unavailable: {exc}") from exc
                        job.state = {"spindles": datum["spindles_after"]}
                        job.event("observation", reason, stage_datum=datum)
                    elif action == "photograph_stage_landmark":
                        if backend != "installed":
                            raise ValueError("A fitted stage and registered slide landmark are required.")
                        from .manual_stage import photograph_passive_location
                        model = notes.stage_registration(args["registration_run"], args["registration_key"])
                        location = await photograph_passive_location(job, model, directory.parent / args["registration_run"])
                        location.update(registration_run=args["registration_run"], registration_key=args["registration_key"])
                        job.event("observation", reason, passive_location=location, registration_run=args["registration_run"])
                    elif action == "observe_handwheel":
                        if backend != "installed":
                            raise ValueError("A fitted clutch reader is required for handwheel observation.")
                        from .manual_control import observe_handwheel
                        from bhms.protocol.errors import BhmsError
                        try:
                            hand = await observe_handwheel(job, args["axis"], args["duration_ms"])
                        except JobCancelled:
                            raise
                        except (BhmsError, RuntimeError, OSError) as exc:
                            raise ValueError(f"Passive handwheel read unavailable on {args['axis']}: {exc}") from exc
                        job.event("status", reason, handwheel=hand, pod_axis=args["axis"])
                    elif action == "annotate_specimen":
                        from .specimen_region import annotation

                        source = control.completed(args["frame_key"], ("capture", "capture_at_exposure", "stage_frame"))
                        marks = await asyncio.to_thread(annotation, directory, source, args["frame_id"],
                                                        args["source_sha256"], args["points"])
                        job.event("annotation", reason, specimen_annotation=marks)
                    elif action == "read_control_image":
                        if backend != "installed" or not device.distal:
                            raise ValueError(
                                "This action needs a fitted independent control camera."
                            )
                        from .control_image import save_control_image

                        name = args["control"]
                        w = await device.distal.inspect(device, name)
                        job.state = {"distal_reader": {name: w}}
                        image = await asyncio.to_thread(
                            save_control_image,
                            directory,
                            device.distal,
                            name,
                            w,
                            args["index"],
                        )
                        job.event("observation", reason, control_image=image)
                    elif action == "find_and_load_slide":
                        if (
                            backend != "installed"
                            or not cassette
                            or device.identity is None
                        ):
                            raise ValueError(
                                "Finding a marked slide needs an installed cassette session and independent label reader."
                            )
                        from triAct.loader.identity.selection import find_and_load

                        if device.metrology:
                            await device.loader_dock(require=True)
                        result = await find_and_load(
                            job, notes, cmd.key, args["slide_uid"]
                        )
                        uid = result["requested_uid"]
                        match = result["status"] == "loaded"
                        note = (
                            f"Verified {uid} on the stage from shelf {result['matched_slot']:02d} at custody revision {result['terminal_revision']}."
                            if match
                            else f"Read {len(result['observations'])} enrolled shelves. {uid} was not found; stage empty at revision {result['terminal_revision']}."
                        )
                        evidence = dict(
                            action=action,
                            status=result["status"],
                            requested_uid=uid,
                            registration_id=result["registration_id"],
                            custody_epoch=result["custody_epoch"],
                            controller_boot=result["controller_boot"],
                            terminal_revision=result["terminal_revision"],
                            inspected=[
                                dict(
                                    slot=o["source_slot"],
                                    slide_uid=o["slide_uid"],
                                    source_images=o["source_images"],
                                    observed_revision=o["loader_revision"],
                                )
                                for o in result["observations"]
                            ],
                        )
                        saved = notes.record(
                            directory.name, cmd.key, "slide.search", note, [evidence]
                        )
                        job.event(
                            "status",
                            note,
                            reason=reason,
                            slide_selection=result,
                            observation=saved,
                            **(
                                {"slide_identity": result["observations"][-1]}
                                if match
                                else {}
                            ),
                        )
                    elif action == "read_slide_identity":
                        if (
                            backend != "installed"
                            or not cassette
                            or device.identity is None
                        ):
                            raise ValueError(
                                "Open a cassette session on a stand with a registered label camera."
                            )
                        from triAct.loader.identity.console import observe as read_label

                        try:
                            proof = await read_label(device, directory)
                        except JobCancelled:
                            raise
                        except Exception as exc:
                            raise ValueError(
                                f"Read-only label observation refused: {exc}"
                            ) from exc
                        note = f"Read slide UID {proof['slide_uid']} on glass from shelf {proof['source_slot']:02d} ({proof['slot_alias']})."
                        evidence = {
                            k: proof[k]
                            for k in (
                                "slide_uid",
                                "slot_alias",
                                "source_slot",
                                "evidence",
                                "cassette_id",
                                "registration_id",
                                "controller_boot",
                                "custody_epoch",
                                "loader_revision",
                                "camera_serial",
                                "scope_id",
                                "qualification_id",
                                "station_id",
                                "mount_id",
                                "qualification_digest",
                                "service_epoch",
                                "observer_operation_id",
                                "source_images",
                            )
                        }
                        entry = notes.record(
                            directory.name,
                            cmd.key,
                            "slide.identity",
                            note,
                            [dict(action=action, **evidence)],
                        )
                        job.event(
                            "status",
                            note,
                            reason=reason,
                            slide_identity=proof,
                            observation=entry,
                        )
                    elif action == "read_objective_identity":
                        if backend != "installed" or device.objective_witness is None:
                            raise ValueError(
                                "A current independently seated objective is required"
                            )
                        record = device.objective_witness
                        job.event(
                            "observation",
                            reason,
                            objective_identity={
                                **device.objective_reader.summary(record),
                                "witness": record,
                            },
                        )
                    elif action == "focus_read":
                        if backend != "installed":
                            raise ValueError(
                                "The optical focus reader requires a configured instrument."
                            )
                        park = device.conf.get("park_survey")
                        op = await device.observe_focus(park=bool(park))
                        job.event(
                            "status",
                            reason,
                            operation=op,
                            **({"park_survey": park} if park else {}),
                        )
                    elif action == "home_focus":
                        if backend != "installed" or "focus_home" not in device.conf:
                            raise ValueError(
                                "Optical homing requires a commissioned focus reader and park station."
                            )
                        from .focus_home import HomeFault, home_focus

                        def publish_home(event):
                            job.event(
                                event["kind"], event["message"], focus_home_step=event
                            )

                        try:
                            result = await home_focus(
                                device,
                                key=device.operation_key,
                                emit=publish_home,
                                cancel=cancel,
                                journal_dir=Path(calibration_dir) / "focus-home",
                            )
                        except HomeFault as exc:
                            job.event(
                                "status", str(exc), focus_home_receipt=exc.receipt
                            )
                            if exc.receipt.get("status") == "indeterminate":
                                raise
                            raise ValueError(str(exc)) from exc
                        await job.guard()
                        datum = result["datum"]
                        entry = notes.record(
                            directory.name,
                            cmd.key,
                            "focus.home",
                            "Optical home reference observed at the final approach.",
                            [
                                dict(
                                    command_key=cmd.key,
                                    action=action,
                                    seq=job.seq + 1,
                                    qualification_id=result["qualification_id"],
                                    calibration_id=result["calibration_id"],
                                    operation_id=datum["optical"]["operation_id"],
                                    spindles=datum["spindles"],
                                    edge_threshold=datum["edge_threshold"],
                                    final_step_max_mm=datum["final_step_max_mm"],
                                )
                            ],
                        )
                        job.event(
                            "calibration",
                            reason,
                            focus_home_receipt=result,
                            observation=entry,
                        )
                    elif action in ("autofocus", "park_field_focus"):
                        if backend != "installed" or "camera_focus" not in device.conf:
                            raise ValueError(
                                "Camera autofocus requires a commissioned dry-objective profile."
                            )
                        from .camera_focus import AutofocusFault, autofocus
                        operation = autofocus
                        if action == "park_field_focus":
                            from .camera_focus import park_field_focus
                            operation = park_field_focus

                        stage = (await device.inventory())["stage"]
                        objective = job.state["referenced_settings"].get("objective")
                        profile = next(
                            (
                                p
                                for p in device.conf["camera_focus"]
                                if str(p["dry_objective"]) == objective
                                and stage in p["slide_ids"]
                            ),
                            None,
                        )
                        if profile is None:
                            raise ValueError(
                                "The current slide and objective have no registered autofocus window."
                            )
                        try:
                            result = await operation(
                                job,
                                key=device.operation_key,
                                config=profile,
                                journal_dir=Path(calibration_dir) / "camera-focus",
                            )
                        except AutofocusFault as exc:
                            job.event("status", str(exc), autofocus_receipt=exc.receipt)
                            if exc.receipt.get("status") == "indeterminate":
                                raise
                            raise ValueError(str(exc)) from exc
                        await job.guard()
                        if action == "park_field_focus":
                            job.event("observation", reason, focus_park_receipt=result)
                        else:
                            entry = notes.record(
                                directory.name, cmd.key, "focus.image",
                                f"Confirmed image focus on {stage} at {objective}×.",
                                [dict(command_key=cmd.key, action=action, seq=job.seq + 1,
                                      frame=result["best_frame"], qualification_id=result["qualification_id"],
                                      best_position_pulses=result["best_position_pulses"])],
                            )
                            job.event("calibration", reason, autofocus_receipt=result, observation=entry)
                    elif action == "remember":
                        entry = notes.record(
                            directory.name,
                            cmd.key,
                            args["topic"].strip(),
                            args["note"].strip(),
                            control.evidence(args["evidence_keys"]),
                        )
                        job.event("decision", reason, observation=entry)
                    elif action == "recall":
                        job.event(
                            "status",
                            reason,
                            observations=notes.find(args["topic"].strip()),
                        )
                    elif action == "jog":
                        await job.turn(args["axis"], args["revolutions"], reason)
                    elif action == "drive":
                        if backend != "installed":
                            raise ValueError(
                                "Signed pod pulse commands use an installed instrument session."
                            )
                        if "from_frame_key" in args:
                            frame = control.completed(args["from_frame_key"], "stage_frame")
                            op = await job.move_from_stage_frame(args["axis"], args["pulses"], frame)
                        else:
                            op = await device.move(args["axis"], pulses=args["pulses"])
                        await job.guard()
                        job.event("move", reason, axis=args["axis"], operation=op)
                    elif action == "capture":
                        if "at_stage_key" in args:
                            if backend != "installed":
                                raise ValueError("A position-bound exposure requires registered stage hardware.")
                            waypoint_key = args["at_stage_key"]
                            waypoint = control.completed(waypoint_key, "position_stage")["stage_position"]
                            await job.capture(reason, at_position=(waypoint_key, waypoint))
                        else:
                            await job.capture(reason)
                    elif action == "capture_at_exposure":
                        if backend != "installed":
                            raise ValueError(
                                "Open an installed session for verified camera exposure control."
                            )
                        await job.capture(reason, exposure_us=args["exposure_us"])
                    elif action == "measure_gauge":
                        if backend != "installed" or not cassette:
                            raise ValueError(
                                "Open an installed cassette session to measure a marked gauge."
                            )
                        from .gauge_measurement import measure_gauge

                        identity = control.completed(
                            args["identity_key"],
                            ("find_and_load_slide", "read_slide_identity"),
                        )
                        result = await measure_gauge(
                            job,
                            cmd.key,
                            args["identity_key"],
                            identity.get("slide_identity"),
                        )
                        extra = {}
                        if result["status"] == "confirmed":
                            fit = result["assessment"]
                            extra["observation"] = notes.record(
                                directory.name,
                                cmd.key,
                                "gauge.spacing",
                                f"Measured an axial ring spacing of {fit['spacing_um']:.3f} µm on {result['label']['slide_uid']}.",
                                [dict(action=action, result=result)],
                            )
                        job.event(
                            "status",
                            reason,
                            gauge_measurement=result,
                            frame=result["samples"][-1]["frame"],
                            **extra,
                        )
                    elif action == "verify_beam_path":
                        if backend != "installed" or not cassette:
                            raise ValueError(
                                "Open an installed cassette session to verify the camera selector."
                            )
                        from .beam_path import verify_selector

                        proof = await verify_selector(job, cmd.key)
                        extra = {}
                        if proof["status"] == "confirmed":
                            extra["observation"] = notes.record(
                                directory.name,
                                cmd.key,
                                "optics.beam_path",
                                f"Verified the camera-port response at both selector detents for {proof['slide']}.",
                                [
                                    dict(
                                        action=action,
                                        qualification_id=proof["qualification_id"],
                                        slide=proof["slide"],
                                        barrel=proof["barrel"],
                                        evidence=proof["evidence"],
                                        measurement=proof["assessment"],
                                        samples=proof["samples"],
                                    )
                                ],
                            )
                        job.event(
                            "status",
                            reason,
                            beam_path_check=proof,
                            frame=proof["samples"][-1]["frame"],
                            **extra,
                        )
                    elif action == "tune_field_optics":
                        if backend != "installed" or not cassette:
                            raise ValueError(
                                "Open an installed cassette session to tune the reference field."
                            )
                        from .field_optics import tune_field

                        result = await tune_field(job, cmd.key)
                        last = result["samples"][-1]
                        extra = {}
                        if result["status"] == "confirmed":
                            selected = result["selected"]
                            extra["observation"] = notes.record(
                                directory.name,
                                cmd.key,
                                "optics.target",
                                f"Resolved the registered target edges at iris {selected['iris_setting']} and condenser {selected['condenser_setting']} for {result['slide']} at {result['objective']}×.",
                                [
                                    dict(
                                        action=action,
                                        qualification_id=result["qualification_id"],
                                        slide=result["slide"],
                                        barrel=result["barrel"],
                                        evidence=result["evidence"],
                                        positions=result["positions"],
                                        confirmation=selected,
                                        samples=[
                                            {
                                                k: sample[k]
                                                for k in (
                                                    "frame",
                                                    "raw_frame",
                                                    "operation_id",
                                                    "sha256",
                                                )
                                            }
                                            for sample in result["samples"]
                                        ],
                                    )
                                ],
                            )
                        job.event(
                            "status",
                            reason,
                            field_optics=result,
                            frame=last["frame"],
                            **extra,
                        )
                    elif action == "adjust_illumination":
                        if backend != "installed" or not cassette:
                            raise ValueError(
                                "Open an installed cassette session to meter a loaded field."
                            )
                        from .illumination import adjust_field

                        result = await adjust_field(
                            job,
                            cmd.key,
                            args["target_fraction"],
                            args["tolerance_fraction"],
                        )
                        extra = {}
                        if result["status"] == "confirmed":
                            sample = result["samples"][-1]
                            extra["observation"] = notes.record(
                                directory.name,
                                cmd.key,
                                "illumination.field",
                                f"Confirmed sensor median {sample['median_fraction']:.1%} at lamp setting {result['final_brightness_pct']:g}%.",
                                [
                                    dict(
                                        command_key=cmd.key,
                                        action=action,
                                        seq=job.seq + 1,
                                        frame=sample["frame"],
                                        raw_frame=sample["raw_frame"],
                                        sha256=sample["sha256"],
                                        operation_id=sample["operation_id"],
                                        qualification_id=result["qualification_id"],
                                        brightness_pct=sample["brightness_pct"],
                                        median_fraction=sample["median_fraction"],
                                    )
                                ],
                            )
                        job.event(
                            "status",
                            reason,
                            illumination=result,
                            frame=result["samples"][-1]["frame"],
                            **extra,
                        )
                    elif action in (
                        "stage_frame",
                        "calibrate_stage",
                        "locate_stage_landmark",
                        "plan_stage_shift",
                        "recover_stage_shift",
                        "verify_stage_shift",
                    ):
                        if backend != "installed" or not cassette:
                            raise ValueError(
                                "Stage registration needs a configured instrument and registered cassette."
                            )
                        from .stage_registration import (
                            calibrate_stage,
                            plan_shift,
                            stage_scope,
                            verify_shift,
                        )

                        if action == "stage_frame":
                            await job.capture_stage_reference(
                                reason, exposure_us=args.get("exposure_us")
                            )
                        elif action == "calibrate_stage":
                            keys = args["frame_keys"]
                            model = await asyncio.to_thread(
                                calibrate_stage,
                                directory,
                                keys,
                                control.stage_frames(keys),
                            )
                            entry = notes.record(
                                directory.name,
                                cmd.key,
                                "stage.registration",
                                f"Measured stage X and Y image displacement on {model['slide']} at {model['signature']['objective']}×.",
                                [dict(action=action, registration=model)],
                            )
                            job.event(
                                "calibration",
                                reason,
                                stage_registration=model,
                                registration_run=entry["run_id"],
                                registration_key=cmd.key,
                            )
                        elif action == "verify_stage_shift":
                            saved = control.completed(
                                args["plan_key"],
                                ("plan_stage_shift", "recover_stage_shift"),
                            )
                            keys = [
                                saved["verification_keys"][-1],
                                args["observed_frame_key"],
                            ]
                            frames = control.stage_frames(keys)
                            observed = await asyncio.to_thread(
                                verify_shift, directory, saved["stage_plan"], frames
                            )
                            job.event(
                                "observation",
                                reason,
                                stage_result=observed,
                                plan_key=args["plan_key"],
                                frame_keys=keys,
                                selected_frame=frames[-1]["frame"],
                            )
                        else:
                            model = notes.stage_registration(
                                args["registration_run"], args["registration_key"]
                            )
                            locating = action == "locate_stage_landmark"
                            keys = (
                                [args["frame_key"]] if locating else args["frame_keys"]
                            )
                            frames = control.stage_frames(keys)
                            async with device.held_homing_leases(include_camera=True):
                                await job.guard()
                                if (
                                    await stage_scope(job)
                                    != frames[-1]["stage_reference"]
                                ):
                                    raise ValueError(
                                        "The stage or optics moved after the verification exposure."
                                    )
                                origin = directory.parent / args["registration_run"]
                                if locating:
                                    from .stage_registration import (
                                        locate_stage_landmark,
                                    )

                                    result = await asyncio.to_thread(
                                        locate_stage_landmark,
                                        directory,
                                        origin,
                                        model,
                                        frames[0],
                                    )
                                elif action == "recover_stage_shift":
                                    from .stage_registration import recover_stage_shift

                                    result = await asyncio.to_thread(
                                        recover_stage_shift,
                                        directory,
                                        origin,
                                        model,
                                        frames,
                                        [args["delta_x_px"], args["delta_y_px"]],
                                    )
                                else:
                                    result = await asyncio.to_thread(
                                        plan_shift,
                                        directory,
                                        model,
                                        frames,
                                        [args["delta_x_px"], args["delta_y_px"]],
                                        registration_directory=origin,
                                    )
                            job.event(
                                "observation",
                                reason,
                                registration_run=args["registration_run"],
                                registration_key=args["registration_key"],
                                verification_keys=keys,
                                **(
                                    {
                                        "stage_location": result,
                                        "selected_frame": frames[0]["frame"],
                                    }
                                    if locating
                                    else {"stage_plan": result}
                                ),
                            )
                    elif action == "inventory":
                        job.event(
                            "status",
                            reason,
                            loader=await inventory(),
                            registered_slots=registered,
                        )
                    elif action == "transfer":
                        fields = (
                            args["direction"],
                            args["slide_id"],
                            args["slot_number"],
                            args["expected_tick"],
                            reason,
                        )
                        if backend == "installed":
                            await job.transfer(*fields)
                        else:
                            await transfer_slide(job, *fields, registered)
                    elif action == "objective":
                        op = await device.objective(args["magnification"])
                        job.state = await device.observe()
                        job.event("move", reason, axis="objective", operation=op)
                    elif action == "optic":
                        op = await device.set_optic(args["control"], args["value"])
                        job.state = await device.observe()
                        job.event("move", reason, axis=args["control"], operation=op)
                    elif action == "finish":
                        result = {
                            "goal": goal,
                            "summary": reason,
                            "state": job.state,
                            "last_frame": job.frame,
                        }
                        if cassette:
                            result["loader"] = await inventory()
                        write_json(directory / "agent-result.json", result)
                        job.event("summary", reason)
                        if control.journal is not None:
                            control.journal.settle(cmd.key, "completed", result=result)
                        cmd.reply.set_result(result)
                        return result
                    # The returned metadata and the browser trace describe the same operation.
                    reply = {
                        k: v
                        for k, v in recorded[0].items()
                        if k not in ("message", "kind")
                    }
                    if control.journal is not None:
                        control.journal.settle(cmd.key, "completed", result=reply)
                    cmd.reply.set_result(reply)
                except ValueError as exc:
                    # Geometry limits are checked by Instrument before dispatch. Keep the
                    # session open so the caller can read pose and choose a bounded move.
                    job.event(
                        "status", str(exc), status="refused", reason=cmd.args["reason"]
                    )
                    if control.journal is not None:
                        control.journal.settle(cmd.key, "reported_error", error=str(exc))
                    cmd.reply.set_exception(exc)
                except Exception as exc:
                    if control.journal is not None:
                        control.journal.settle(cmd.key, "outcome_unknown", error=str(exc))
                    cmd.reply.set_exception(UnknownEffect(str(exc)))
                    raise
            raise JobCancelled("External control was stopped at a command boundary.")

    return asyncio.run(main())
