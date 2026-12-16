"""Bounded AX01 camera autofocus for registered dry slides on the installed stand.

Coordinates are qualified spindle pulses. All image evidence comes from the
original RAW captures. The sample bracket describes the resolution of the
discrete search; it is not a statistical interval or a measured depth of field.
"""

import asyncio
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from triAct.camera.owner import advanced
from triAct.loader.endpoint import SENSOR
from .focus_home import (
    compact,
    custody_state,
    digest,
    HomeRefused,
    idle,
    lock_scope,
    qualified_turret_detent,
    raw_inputs,
    write,
)
from .micrometer_vision import focus_score

AXIS = "AX01"
CAMERA_FIELDS = (
    "camera_id",
    "serial",
    "stream_epoch",
    "width",
    "height",
    "valid_bits",
    "storage_bits",
    "fourcc",
    "exposure_us",
    "exposure_source",
    "gain_pct",
    "gain_source",
    "configured_exposure_us",
    "requested_exposure_us",
    "byte_order",
    "row_padding_bytes",
    "valid_bit_alignment",
    "row_order",
    "resolution_index",
    "sdk_pixel_format",
)
MAX_PATH_MM = 0.5
MAX_STEP_MM = 0.05


class AutofocusFault(RuntimeError):
    def __init__(self, message, receipt):
        super().__init__(message)
        self.receipt = receipt


def validate_autofocus(config, axes):
    if not isinstance(config, dict) or not {f"AX{i:02}" for i in range(1, 10)} <= set(axes):
        raise ValueError("Camera autofocus needs the installed nine-axis dry stand")
    if (
        not isinstance(config.get("qualification_id"), str)
        or not config["qualification_id"].strip()
    ):
        raise ValueError("Missing dry-objective clearance qualification")
    slides = config.get("slide_ids")
    if (
        not isinstance(slides, list)
        or not slides
        or not all(isinstance(s, str) and s.strip() for s in slides)
        or len(set(slides)) != len(slides)
    ):
        raise ValueError("Register the qualified dry slides")
    for k in ("dry_objective", "coarse_axis_position", "step_pulses", "encoder_sign", "settle_ms"):
        if type(config.get(k)) is not int:
            raise ValueError("Expected integer " + k)
    if (
        config["dry_objective"] not in (4, 10, 20, 40)
        or str(config["dry_objective"]) not in axes["AX05"].get("settings", {})
    ) or "camera" not in axes["AX08"].get("settings", {}):
        raise ValueError("Qualify a fitted dry objective and camera beam path")

    def window(w):
        return (
            isinstance(w, (list, tuple))
            and len(w) == 2
            and all(type(n) is int for n in w)
            and w[0] <= w[1]
        )

    xy = config.get("xy_window_pulses")
    if "field_travel" not in config and (
        not isinstance(xy, (list, tuple)) or len(xy) != 2 or not all(window(w) for w in xy)
    ):
        raise ValueError("Qualify both stage coordinates")
    win = config.get("focus_window_pulses")
    step = config["step_pulses"]
    if (
        not window(win)
        or not 5 <= step <= 1500
        or win[1] - win[0] != 4 * step
        or config["encoder_sign"] not in (-1, 1)
        or not 0 <= config["settle_ms"] <= 2000
    ):
        raise ValueError(
            "Require five equally spaced, independently resolvable fine-focus positions"
        )
    for k in ("max_mm_per_pulse", "stop_allowance_mm", "max_path_mm"):
        if type(config.get(k)) not in (float, int) or not math.isfinite(config[k]):
            raise ValueError("Invalid commissioned travel bound " + k)
    if not (
        0 < config["max_mm_per_pulse"]
        and 0 <= config["stop_allowance_mm"]
        and step * config["max_mm_per_pulse"] + config["stop_allowance_mm"] <= MAX_STEP_MM
        and 0 < config["max_path_mm"] <= MAX_PATH_MM
    ):
        raise ValueError("Commissioned camera focus exceeds its dry travel limits")
    if "field_travel" in config:
        from .field_focus import validate

        validate(config, axes)
    return config


def native_pixels(path, meta, *, mmap_mode="r"):
    """Read the original stored photosites, verifying geometry, encoding and full payload hash."""
    pixels = np.load(path, allow_pickle=False, mmap_mode=mmap_mode)
    bits = meta["valid_bits"]
    if (
        bits not in (8, 10, 12, 14, 16)
        or meta["storage_bits"] != (8 if bits == 8 else 16)
        or pixels.shape != (meta["height"], meta["width"])
        or pixels.dtype.kind != "u"
        or pixels.dtype.itemsize * 8 != meta["storage_bits"]
        or meta["byte_order"] not in ("big", "little")
        or (bits > 8 and pixels.dtype.str[0] != ("<" if meta["byte_order"] == "little" else ">"))
        or meta["valid_bit_alignment"] != "lsb"
        or meta["row_padding_bytes"] != 0
        or not pixels.flags.c_contiguous
        or hashlib.sha256(memoryview(pixels).cast("B")).hexdigest() != meta["sha256"]
    ):
        raise ValueError("Native pixel dimensions, storage or SHA-256 disagree with the camera")
    if meta["fourcc"] not in ("RGGB", "BGGR", "GBRG", "GRBG", "YYYY"):
        raise ValueError("Unsupported native color-filter layout")
    return pixels


def native_photosites(path, meta):
    """Read the centered native region with its original Bayer photosites, even when clipped."""
    pixels = native_pixels(path, meta)
    if min(pixels.shape) < 32:
        raise ValueError("Native focus region requires at least 32 photosites per dimension")
    sy, sx = (min(512, n - n % 4) for n in pixels.shape)
    top, left = ((n - size) // 4 * 2 for n, size in zip(pixels.shape, (sy, sx)))
    region = pixels[top : top + sy, left : left + sx].astype(np.float64)
    span = 2 ** meta["valid_bits"] - 1
    if np.max(region) > span:
        raise ValueError("Sensor counts exceed the declared native bit depth")
    return region, span, [left, top, sx, sy]


def native_region(path, meta):
    """Reduce whole Bayer cells and qualify a textured region for focus or registration."""
    region, span, box = native_photosites(path, meta)
    sy, sx = region.shape
    floor = float(np.mean(region <= span * 0.005))
    ceiling = float(np.mean(region >= span * 0.995))
    if floor > 0.02 or ceiling > 0.02:
        raise ValueError("The native focus region is clipped at black or saturation")
    if meta["fourcc"] in ("RGGB", "BGGR", "GBRG", "GRBG"):
        # Average full color cells so periodic Bayer gains cannot masquerade as sharp detail.
        region = region.reshape(sy // 2, 2, sx // 2, 2).mean(axis=(1, 3))
    normalized = region / span
    lo, hi = np.percentile(normalized, [2, 98])
    mean = float(np.mean(normalized))
    if hi - lo < 0.035 or not 0.06 <= mean <= 0.94:
        raise ValueError("Insufficient native intensity range for a dry-slide focus search")
    return normalized, dict(
        mean=mean,
        contrast=float(hi - lo),
        black_fraction=floor,
        saturated_fraction=ceiling,
        raw_roi_xywh=box,
    )


def pixel_evidence(path, meta):
    region, evidence = native_region(path, meta)
    return dict(score=focus_score(region), **evidence)


def timestamp(text):
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("Camera request and pull timestamps must include their UTC offset")
    return dt.timestamp()


async def autofocus(job, *, key, journal_dir=None, config=None):
    """Scan five native-frame positions, repeat the interior winner on reversal and confirm at rest."""
    return await _field_operation(job, key, journal_dir, config, parking=False)


async def park_field_focus(job, *, key, journal_dir=None, config=None):
    """Return AX01 to the separately witnessed stage-travel park for this slide and objective."""
    return await _field_operation(job, key, journal_dir, config, parking=True)


async def _field_operation(job, key, journal_dir, config, *, parking):
    if not isinstance(key, str) or not 1 <= len(key) <= 180:
        raise ValueError("Supply a unique bounded autofocus key")
    d = job.device
    configured = d.conf["camera_focus"]
    profiles = configured if isinstance(configured, list) else [configured]
    if config is None and len(profiles) != 1:
        inventory = await d.inventory()
        turret = await d.axis_state("AX05")
        parked = await qualified_turret_detent(d, turret)
        detents = d.axes["AX05"]["settings"]
        candidates = [
            p
            for p in profiles
            if inventory["stage"] in p["slide_ids"]
            and detents.get(str(p["dry_objective"])) == parked
        ]
        if len(candidates) != 1:
            raise ValueError(
                "Require one qualified focus window for the current dry slide and objective"
            )
        config = candidates[0]
    if config is not None and config not in profiles:
        raise ValueError(
            "The requested autofocus qualification is absent from the installed stand profile"
        )
    c = validate_autofocus(profiles[0] if config is None else config, d.axes)
    current_qualifications = sorted(
        {c["qualification_id"], *(p["qualification_id"] for p in profiles)}
    )
    ref = d.conf["focus_reference"]
    lo, hi = c["focus_window_pulses"]
    step = c["step_pulses"]
    scope = Path(
        journal_dir or (Path(d.conf["ports"]).resolve().parent / "camera-focus-attempts")
    ) / digest(ref["scope_id"])
    attempt = scope / (digest(key) + ".json")
    pending = scope / "pending.json"
    r = dict(
        status="starting",
        key=key,
        qualification_id=c["qualification_id"],
        scope_id=ref["scope_id"],
        mount_id=ref["mount_id"],
        axis=AXIS,
        objective=c["dry_objective"],
        samples=[],
        moves=[],
        qualified_path_bound_mm=0.0,
        camera_id=d.conf["camera_id"],
    )
    field = None
    if "field_travel" in c:
        from .field_focus import FieldScope

        field = FieldScope(job, c["field_travel"])
        r.update(
            field_travel=dict(c["field_travel"]),
            carriage_photographs=field.receipts,
            purpose="park" if parking else "focus",
            contact_checks=[],
        )
    elif parking:
        raise ValueError("Register a physical dry-focus corridor before requesting travel park")
    travel_lo, travel_hi = (min(lo, field.park), max(hi, field.park)) if field else (lo, hi)
    pins = {}
    fixed_inventory = None
    camera = None
    last_stamp = None
    operation_ids = set()
    owned = False
    unknown = False

    def check():
        if job.cancel() or d.cancel():
            raise RuntimeError("Camera autofocus cancelled")
        d.check_homing_leases()

    async def guard_loader(active):
        check()
        inv = await d.inventory()
        h = await d.focus_interlocks()
        raw_inputs(h, active)
        bits = inv["sensors"]

        def on(name):
            return bool(bits & (1 << SENSOR.index(name)))

        required = (
            "chain",
            "rack",
            "index_valid",
            "x_clear",
            "jaw_open",
            "grip_empty",
            "stage_glass",
            "clip_closed",
            "gate_closed",
            "braked",
            "io_healthy",
        )
        forbidden = (
            "motion",
            "condenser_supply",
            "brake_free",
            "x_stage",
            "x_slot",
            "jaw_grip",
            "grip_glass",
            "stage_empty",
            "gate_open",
            "clip_open",
        )
        if (
            inv["uncertain"]
            or inv["action"]
            or inv["stage"] not in c["slide_ids"]
            or not all(on(k) for k in required)
            or any(on(k) for k in forbidden)
        ):
            raise ValueError(
                "Require a registered dry slide on stage and the braked loader parked clear"
            )
        if fixed_inventory is not None and custody_state(inv) != fixed_inventory:
            raise RuntimeError("Slide custody changed during camera autofocus")
        return inv

    async def snapshot():
        check()
        states = {}
        for a in sorted(d.axes, key=lambda a: (a in ("AX01", "AX02"), a)):
            state = await d.axis_state(a)
            if field:
                pin = field.spindle(state)
            else:
                idle(state)
                pin = compact(state)
            if state["axis"] != a or (pins and pin != pins[a]):
                raise RuntimeError("An installed spindle identity or position changed: " + a)
            states[a] = state
        inv = await guard_loader({0})
        return states, inv

    def motion_cost(pulses):
        return abs(pulses) * c["max_mm_per_pulse"] + c["stop_allowance_mm"] if pulses else 0.0

    async def capture(phase):
        nonlocal camera, last_stamp
        await snapshot()

        async def witness_before_exposure():
            await field.photograph("before " + phase)
            inv = await guard_loader({0})
            r["contact_checks"].append(await field.contacts(pins, inv, parked=False))
            field.fresh()

        seq = len(r["samples"]) + 1
        t0 = time.time()
        frame = await job.capture(
            "Acquire native dry-slide focus evidence",
            key="af-camera-" + digest(key + ":" + str(seq)),
            **({"before_exposure": witness_before_exposure} if field else {}),
        )
        t1 = time.time()
        if field:
            field.fresh()
            await field.photograph("after " + phase)
        _, inv = await snapshot()
        if field:
            r["contact_checks"].append(await field.contacts(pins, inv, parked=False))
        meta = frame["sensor"]
        id = meta["frame_id"]
        if (
            meta["camera_id"] != d.conf["camera_id"]
            or meta["serial"] != d.conf["camera_serial"]
            or not meta["operation_id"]
            or meta["operation_id"] in operation_ids
            or not meta["stream_epoch"]
            or any(q["frame_id"] == id for q in r["samples"])
            or not t0 - 0.25
            <= timestamp(meta["request_utc"])
            <= timestamp(meta["pull_utc"])
            <= t1 + 0.25
        ):
            raise ValueError("Camera identity, acquisition time or frame provenance is stale")
        signature = {k: meta[k] for k in CAMERA_FIELDS}
        if camera is not None and signature != camera:
            raise ValueError("Camera stream, exposure, gain or native readout changed")
        barrier = (meta["barrier_sequence"], meta["barrier_device_timestamp_us"])
        stamp = (meta["sequence"], meta["device_timestamp_us"])
        if (
            stamp == (None, None)
            or not advanced(last_stamp, barrier)
            or not advanced(barrier, stamp)
        ):
            raise ValueError("Camera did not advance beyond its independent exposure flush")
        evidence = await asyncio.to_thread(pixel_evidence, job.dir / frame["raw_frame"], meta)
        if r["samples"] and abs(evidence["mean"] / r["samples"][0]["mean"] - 1) > 0.08:
            raise ValueError("Image brightness drift exceeds the qualified comparison range")
        sample = dict(
            phase=phase,
            position_pulses=pins[AXIS]["absolute_pulses"],
            encoder_edges=pins[AXIS]["encoder_edges"],
            frame=frame["frame"],
            raw_frame=frame["raw_frame"],
            frame_id=id,
            operation_id=meta["operation_id"],
            sha256=meta["sha256"],
            sequence=stamp[0],
            device_timestamp_us=stamp[1],
            **evidence,
        )
        camera, last_stamp = signature, stamp
        operation_ids.add(meta["operation_id"])
        r["samples"].append(sample)
        r["camera_settings"] = camera
        job.event(
            "observation",
            f"Native focus score {sample['score']:.5f} at {sample['position_pulses']:+d} pulses.",
            focus_sample=sample,
            frame=sample["frame"],
        )
        await asyncio.to_thread(write, attempt, r)
        return sample

    async def position(target):
        nonlocal unknown
        states, _ = await snapshot()
        state = states[AXIS]
        count = target - state["absolute_pulses"]
        if not count:
            return
        if field:
            await field.photograph("before AX01 train")
            # The photographic acquisition may take longer than a spindle/contact reading.
            await snapshot()
        bound = r["qualified_path_bound_mm"] + motion_cost(count)
        if (
            not travel_lo <= target <= travel_hi
            or not state["lower"] <= target <= state["upper"]
            or not 5 <= abs(count) <= state["max_move"]
            or bound > c["max_path_mm"] + 1e-9
        ):
            raise ValueError("Finite focus move exceeds its qualified window, rail or path budget")
        move = dict(
            key="af-motion-" + digest(key + ":" + str(len(r["moves"]) + 1)),
            from_pulses=state["absolute_pulses"],
            target_pulses=target,
            pulses=count,
        )
        await asyncio.to_thread(
            write,
            pending,
            dict(
                qualification_id=c["qualification_id"],
                existing_qualifications=current_qualifications,
                key=key,
                move=move,
            ),
        )
        r["moves"].append(move)
        checked = False

        def before(s, opt):
            nonlocal checked
            check()
            o = opt["result"]
            if field:
                field.fresh()
            if (
                compact(s) != pins[AXIS]
                or o["reader_epoch"] != d.reader_epoch
                or o["health"] != "healthy"
                or any(
                    o[k] != ref[k]
                    for k in ("uid", "boot", "scope_id", "mount_id", "calibration_id")
                )
                or not o["received_monotonic_ns"]
                <= time.monotonic_ns()
                <= o["valid_until_monotonic_ns"]
            ):
                raise HomeRefused("Independent optical or spindle evidence changed before launch")
            checked = True

        task = asyncio.create_task(d.move(AXIS, pulses=count, key=move["key"], home_check=before))
        try:
            async with asyncio.timeout(abs(count) * 0.1 + 4):
                while not task.done():
                    done, _ = await asyncio.wait({task}, timeout=0.09)
                    if not done:
                        await guard_loader({0, 1})
                op = await task
            result = op["result"]
            s = await d.axis_state(AXIS)
            idle(s)
            delta = c["encoder_sign"] * (s["encoder_edges"] - state["encoder_edges"])
            if not (
                checked
                and op.get("id")
                and op.get("pod_axis") == AXIS
                and op["arguments"]["pulses"] == count
                and result["hub_port"] == AXIS
                and result["motor_permit"] is False
                and 0 <= result["vm_off_mv"] < 1000
                and (s["uid"], s["boot"]) == (state["uid"], state["boot"])
                and s["absolute_pulses"] == result["absolute_pulses"] == target
                and s["encoder_edges"] == result["encoder_edges"]
                and delta == result["delta_edges"]
                and delta * count > 0
                and abs(delta * 75 - count * 17) <= 75
            ):
                raise RuntimeError(
                    "Finite pulse, signed spindle or released rail disagrees with autofocus receipt"
                )
            pins[AXIS] = compact(s)
            move.update(
                operation_id=op["id"],
                receipt=result,
                readback=pins[AXIS],
                optical_operation=op.get("focus_before", {}).get("id"),
            )
            r["qualified_path_bound_mm"] = bound
            await snapshot()
            if field:
                await field.photograph("after AX01 train")
            await asyncio.to_thread(write, attempt, r)
            pending.unlink()
        except BaseException as exc:
            unknown = True
            if not task.done():
                task.cancel()
            if getattr(exc, "effect", None) == "none":
                try:
                    async with asyncio.timeout(1.5):
                        await snapshot()
                    unknown = False
                    pending.unlink(missing_ok=True)
                except Exception:
                    pass
            if unknown:
                try:
                    async with asyncio.timeout(4):
                        if hasattr(d, "stop_homing"):
                            await d.stop_homing(AXIS)
                        else:
                            ident, client = d.ports[AXIS]
                            await client.stop(
                                "Autofocus motion outcome uncertain",
                                device_ids=[ident],
                                wait_ms=2500,
                            )
                        s = await d.axis_state(AXIS)
                        h = await d.focus_interlocks()
                        move["rail_off_verified"] = (
                            not s["motor_permit"] and 0 <= s["vm_mv"] < 1000 and h["active"] == 0
                        )
                except Exception as stop_error:
                    move["stop_error"] = str(stop_error)
            # Consume the local dispatch exception after issuing the independent stop.
            # A stalled client must not delay cutting torque or releasing the lease.
            if not task.done():
                await asyncio.wait({task}, timeout=1.0)
            if task.done() and not task.cancelled():
                task.exception()
            raise
        job.event(
            "move", f"Fine-focus rail released at {target:+d} pulses.", axis=AXIS, operation=op
        )
        if c["settle_ms"]:
            await asyncio.sleep(c["settle_ms"] * 0.001)

    def segments(start, target):
        # Bound each physical train, including transit and the return to the image peak.
        delta = target - start
        if not field or delta == 0:
            return [target] if delta else []
        n = (abs(delta) + step - 1) // step
        stops = [start + (1 if delta > 0 else -1) * (abs(delta) * i // n) for i in range(1, n + 1)]
        if min(abs(b - a) for a, b in zip([start] + stops, stops)) < 5:
            raise ValueError("Travel corridor cannot resolve this final short focus increment")
        return stops

    async def reach(target):
        for stop in segments(pins[AXIS]["absolute_pulses"], target):
            await position(stop)

    try:
        with lock_scope(scope):
            if attempt.exists():
                raise ValueError("Autofocus key already journaled; inspect its receipt")
            if pending.exists():
                earlier = json.loads(pending.read_text())
                if c["qualification_id"] in earlier.get(
                    "existing_qualifications", [earlier["qualification_id"]]
                ):
                    raise ValueError(
                        "Unknown autofocus motion requires independent recommissioning"
                    )
            async with d.held_homing_leases(include_camera=True):
                if field:
                    await field.open()
                states, inv = await snapshot()
                pins = {a: field.spindle(s) if field else compact(s) for a, s in states.items()}
                fixed_inventory = custody_state(inv)
                start = pins[AXIS]["absolute_pulses"]
                parked = await qualified_turret_detent(d, states["AX05"])
                allowed = lo <= start <= hi
                if field:
                    allowed = (
                        travel_lo <= start <= travel_hi
                        if parking
                        else allowed or start == field.park
                    )
                if (
                    not allowed
                    or not states[AXIS]["lower"] <= travel_lo <= travel_hi <= states[AXIS]["upper"]
                    or pins["AX02"]["absolute_pulses"] != c["coarse_axis_position"]
                    or parked != d.axes["AX05"]["settings"][str(c["dry_objective"])]
                    or pins["AX08"]["absolute_pulses"] != d.axes["AX08"]["settings"]["camera"]
                    or not field
                    and any(
                        not w[0] <= pins[a]["absolute_pulses"] <= w[1]
                        for a, w in zip(("AX03", "AX04"), c["xy_window_pulses"])
                    )
                ):
                    raise ValueError(
                        "Stage, coarse focus, dry objective or camera path is outside its qualified pose"
                    )
                grid = list(range(lo, hi + 1, step))
                if (not field and start - lo < hi - start) or (
                    field and abs(hi - start) < abs(lo - start)
                ):
                    grid.reverse()
                route = [field.park] if parking else [*grid, grid[1]]
                path = [start]
                for at in route:
                    path.extend(segments(path[-1], at))
                moves = [b - a for a, b in zip(path, path[1:])]
                worst = sum(motion_cost(n) for n in moves)
                if (
                    worst > c["max_path_mm"] + 1e-9
                    or max(map(abs, moves), default=0) > states[AXIS]["max_move"]
                ):
                    raise ValueError(
                        "Qualified cumulative travel or per-move limit cannot finish the focus scan"
                    )
                r.update(
                    status="parking" if parking else "scanning",
                    slide_id=inv["stage"],
                    initial_spindles=dict(pins),
                    loader_custody=fixed_inventory,
                    configured_window_pulses=[lo, hi],
                    initial_position_pulses=start,
                    complete_scan_path_bound_mm=worst,
                )
                await asyncio.to_thread(write, attempt, r)
                owned = True
                if pending.exists():
                    pending.replace(scope / ("superseded-" + digest(earlier["key"]) + ".json"))
                if field:
                    await field.photograph("initial")
                    _, inv = await snapshot()
                    if start == field.park or lo <= start <= hi:
                        r["contact_checks"].append(
                            await field.contacts(pins, inv, parked=start == field.park)
                        )
                    if parking:
                        await reach(field.park)
                        await field.photograph("returned park")
                        _, inv = await snapshot()
                        r["park"] = await field.contacts(pins, inv, parked=True)
                        r.update(
                            status="parked",
                            final_spindles=dict(pins),
                            park_axis_position=field.park,
                        )
                        await asyncio.to_thread(write, attempt, r)
                        return r
                    if start == field.park:
                        await reach(grid[0])
                await capture("initial")
                survey = []
                for at in grid:
                    await reach(at)
                    survey.append(await capture("scan"))
                idx = max(range(5), key=lambda i: survey[i]["score"])
                if idx in (0, 4):
                    raise ValueError(
                        "Peak lies at the sampled travel boundary; a separate window qualification is needed"
                    )
                peak = survey[idx]
                score = peak["score"]
                if (
                    score <= 0
                    or score < 1.10 * max(survey[0]["score"], survey[-1]["score"])
                    or score < 1.025 * max(q["score"] for q in survey if q is not peak)
                ):
                    raise ValueError(
                        "No distinct interior focus peak above the neighboring native-frame scores"
                    )
                target = peak["position_pulses"]
                await reach(target)
                repeats = [await capture("reverse_approach"), await capture("stationary_repeat")]
                if (
                    any(abs(q["score"] / score - 1) > 0.12 for q in repeats)
                    or abs(repeats[0]["score"] / repeats[1]["score"] - 1) > 0.08
                ):
                    raise ValueError(
                        "Reverse approach and stationary repeat failed to reproduce the native-image focus score"
                    )
                await snapshot()
                r.update(
                    status="focused",
                    best_position_pulses=target,
                    best_frame=peak["frame"],
                    repeat_frames=[q["frame"] for q in repeats],
                    final_frame=repeats[-1]["frame"],
                    best_score=score,
                    uncertainty=dict(
                        neighbor_bracket_pulses=[target - step, target + step],
                        sampling_radius_pulses=step,
                        sampling_radius_mm_upper_bound=motion_cost(step),
                        interpretation="Adjacent sampled positions bounding the discrete peak; physical focal depth was not measured.",
                    ),
                    final_spindles=dict(pins),
                )
                await asyncio.to_thread(write, attempt, r)
                return r
    except BaseException as exc:
        r.update(status="indeterminate" if unknown else "not_focused", error=str(exc))
        if owned:
            await asyncio.to_thread(write, attempt, r)
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise AutofocusFault(str(exc), r) from exc
