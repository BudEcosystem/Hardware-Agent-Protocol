"""Autonomous stage-Z referencing from a live independent park witness and finite released jogs.

This module returns a witnessed optical datum. It leaves every underlying
gateway coordinate untouched. Physical commissioning must bound true Z travel
(including reversals and rail release) for each issued pulse on this stand.
"""

import asyncio
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import time

from triAct.loader.endpoint import SENSOR

PARK = (-3.9, -1.8)
NET_LIMIT = 1.6
PATH_LIMIT = 4.5
HARD = ("global_ok", "focus_ok", "stop_ok", "lower_ok", "upper_ok", "vin_ok", "watchdog_ok")
PARK_CONTACTS = (
    "chain",
    "rack",
    "index_valid",
    "x_clear",
    "jaw_open",
    "grip_empty",
    "clip_closed",
    "gate_closed",
    "braked",
    "io_healthy",
    "stage_safe",
)
AXIS_KEYS = ("axis", "uid", "boot", "absolute_pulses", "encoder_edges")
CUSTODY = (
    "cassette_id",
    "registration_id",
    "controller_boot",
    "custody_epoch",
    "revision",
    "phase",
    "stage",
    "slots",
)
EDGE_JITTER = 0.08


class HomeRefused(ValueError):
    """The pre-dispatch check observed a mismatch before the motor command."""

    effect = "none"


class HomeFault(RuntimeError):
    def __init__(self, message, receipt):
        super().__init__(message)
        self.receipt = receipt


def validate_home(config, axes, focus_reference):
    if not isinstance(config, dict) or not isinstance(focus_reference, dict):
        raise ValueError("Missing focus/optical qualification")
    for k in ("qualification_id", "park_station_id", "axis", "calibration_id"):
        if not isinstance(config.get(k), str) or not config[k].strip():
            raise ValueError("Missing focus-home " + k)
    if config["axis"] not in ("AX01", "AX02") or not {"AX01", "AX02", "AX05"} <= set(axes):
        raise ValueError("Configure both coaxial focus pods and the objective pod")
    if config["calibration_id"] != focus_reference.get("calibration_id"):
        raise ValueError("Optical profile changed")
    for k in ("stage_sign", "encoder_sign"):
        if type(config.get(k)) is not int or config[k] not in (-1, 1):
            raise ValueError("Expected signed " + k)
    for k in ("coarse_pulses", "fine_pulses", "objective_axis_position"):
        if type(config.get(k)) is not int:
            raise ValueError("Expected integer " + k)
    if not 5 <= config["fine_pulses"] <= config["coarse_pulses"] <= 1500:
        raise ValueError(
            "Each qualified jog must be large enough to measure the signed spindle displacement"
        )
    for k in ("min_mm_per_pulse", "max_mm_per_pulse", "directional_slack_mm", "stop_allowance_mm"):
        v = config.get(k)
        if type(v) not in (float, int) or not math.isfinite(v) or v < 0:
            raise ValueError("Invalid physical bound " + k)
    if not 0 < config["min_mm_per_pulse"] <= config["max_mm_per_pulse"]:
        raise ValueError("Invalid true-Z interval per pulse")
    if (
        config["fine_pulses"] * config["max_mm_per_pulse"] + config["stop_allowance_mm"]
        > 0.02500001
        or config["coarse_pulses"] * config["max_mm_per_pulse"] + config["stop_allowance_mm"]
        > 0.10000001
    ):
        raise ValueError("Jogs are too coarse for the qualified optical aperture")
    if config["directional_slack_mm"] > 0.25:
        raise ValueError("Unqualified reversal slack")
    return config


def compact(s):
    pinned = {k: s[k] for k in AXIS_KEYS}
    if s.get("clutch_required"):
        pinned["clutch_epoch"] = s["clutch_epoch"]
    return pinned


async def qualified_turret_detent(device, spindle):
    """Return the nominal profile coordinate of the freshly confirmed parked barrel.

    The actual landing and encoder counts stay in spindle and are pinned for
    the duration of the focus operation. Exact-position profiles keep their
    original comparison even when an optical reader is present.
    """
    idle(spindle)
    position = spindle["absolute_pulses"]
    read = getattr(device, "seated_objective", None)
    if read is None:
        if (
            getattr(device, "objective_reader", None) is not None
            or device.conf.get("objective_reader")
            or "seek_radius_pulses" in device.axes["AX05"]
        ):
            raise RuntimeError("Registered station lacks an independent seated-objective read")
        return position
    observed = await read(spindle)
    joint = getattr(device, "objective_reader", None)
    if joint is None or "seek_radius_pulses" not in joint.record["axis"]:
        return position
    axis = joint.record["axis"]
    nominal = axis["settings"].get(observed["objective"].removesuffix("x"))
    if (
        nominal is None
        or joint.state["status"] != "seated"
        or joint.state.get("landing_pulses") != position
        or abs(position - nominal) > axis["seek_radius_pulses"]
    ):
        raise RuntimeError("Objective differs from its optically confirmed, committed landing")
    return nominal


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def write(path, data):
    temp = path.with_suffix(".pending")
    with temp.open("w") as f:
        json.dump(data, f, sort_keys=True, allow_nan=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append_step(path, step):
    with path.open("a") as file:
        file.write(json.dumps(step, sort_keys=True, allow_nan=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


@contextmanager
def lock_scope(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def raw_inputs(h, active):
    if (
        any(h.get(name) is not True for name in HARD)
        or h.get("inputs", 0) & 0x7F != 0x7F
        or h.get("active") not in active
    ):
        raise RuntimeError("Carrier hard interlock or active motor branch changed")


def custody_state(inv):
    return {
        **{k: inv[k] for k in CUSTODY},
        "selected_slot": 1 + ((inv["sensors"] >> SENSOR.index("index_1")) & 7),
    }


def valid_inventory(inv):
    bits = inv["sensors"]

    def on(name):
        return bool(bits & (1 << SENSOR.index(name)))

    def matches(place, identity):
        return on(place + "_glass") == bool(identity) and on(place + "_empty") != bool(identity)

    shelf = (bits >> SENSOR.index("index_1")) & 7
    if (
        inv["uncertain"]
        or inv["action"]
        or any(not on(k) for k in PARK_CONTACTS)
        or any(
            on(k)
            for k in (
                "motion",
                "condenser_supply",
                "brake_free",
                "x_stage",
                "x_slot",
                "jaw_grip",
                "grip_glass",
                "gate_open",
                "clip_open",
            )
        )
        or len(inv["slots"]) != 6
        or shelf >= 6
        or not matches("slot", inv["slots"][shelf])
        or not matches("stage", inv["stage"])
    ):
        raise RuntimeError("Loader, stage clearance, brake, custody or park contacts changed")


def idle(s):
    if not s["reference_valid"] or s["motor_permit"] or not 0 <= s["vm_mv"] < 1000:
        raise RuntimeError("Idle commissioned spindle and de-energized rail required: " + s["axis"])


def extend(bounds, total, sign, n, profile, reversal):
    slack = profile["directional_slack_mm"] if reversal else 0.0
    settle = profile["stop_allowance_mm"]
    least = max(0.0, n * profile["min_mm_per_pulse"] - slack)
    most = n * profile["max_mm_per_pulse"]
    step = (least - settle, most + settle) if sign > 0 else (-most - settle, -least + settle)
    result = (bounds[0] + step[0], bounds[1] + step[1])
    path = total + most + settle
    if result[0] < -NET_LIMIT - 1e-9 or result[1] > NET_LIMIT + 1e-9 or path > PATH_LIMIT + 1e-9:
        raise ValueError("Physically bounded reference search exhausted its travel budget")
    return result, path


def check_park(p, nonce, axes, ref, profile, requested_at):
    now = time.monotonic_ns()
    if not (
        p.get("source") == "independent-station"
        and p.get("station_id") == profile["park_station_id"]
        and p.get("qualification_id") == profile["qualification_id"]
        and p.get("scope_id") == ref["scope_id"]
        and p.get("mount_id") == ref["mount_id"]
        and p.get("in_band") is True
        and p.get("challenge") == nonce
        and all(type(p.get(k)) in (int, float) and math.isfinite(p[k]) for k in ("lo_mm", "hi_mm"))
        and PARK[0] <= p["lo_mm"] < p["hi_mm"] <= PARK[1]
        and p.get("axes") == axes
        and p.get("host_boot_id") == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        and requested_at
        <= p["issued_monotonic_ns"]
        <= p["received_monotonic_ns"]
        <= now
        <= p["valid_until_monotonic_ns"]
        and p["valid_until_monotonic_ns"] - p["issued_monotonic_ns"] <= 120_000_000
    ):
        raise ValueError(
            "Independent in-band station witness did not bind this request and its focus snapshots"
        )


async def home_focus(device, *, key, park_witness=None, emit=None, cancel=None, journal_dir=None):
    """Acquire a new focus datum within a qualified park band; never replay an uncertain search."""
    if not isinstance(key, str) or not 1 <= len(key) <= 180:
        raise ValueError("A bounded unique search key is required")
    ref = device.conf["focus_reference"]
    cfg = validate_home(device.conf["focus_home"], device.axes, ref)
    axis = cfg["axis"]
    all_axes = tuple(sorted(device.axes, key=lambda a: (a in ("AX01", "AX02"), a)))
    index = int(axis[2:])
    base = (
        Path(journal_dir)
        if journal_dir is not None
        else Path(device.conf["ports"]).resolve().parent / "focus-home-attempts"
    )
    scope = base / digest(ref["scope_id"])
    attempt = scope / (digest(key) + ".json")
    pending = scope / "pending.json"
    trace = scope / (digest(key) + ".steps.jsonl")
    receipt = dict(
        status="starting",
        key=key,
        axis=axis,
        qualification_id=cfg["qualification_id"],
        calibration_id=ref["calibration_id"],
        scope_id=ref["scope_id"],
        mount_id=ref["mount_id"],
        steps=[],
        events=[],
        prior_gateway_coordinates_preserved=True,
    )
    expected = {}
    custody = {}
    baseline = {}
    bounds = (0.0, 0.0)
    total = 0.0
    last_sign = 0
    inflight = False
    fault_result = None
    attempt_owned = False

    def signal(kind, message, **data):
        event = dict(kind=kind, message=message, **data)
        receipt["events"].append(event)
        if emit is not None:
            emit(event)

    def cancelled():
        if device.cancel() or (cancel and cancel()):
            raise RuntimeError("Reference search cancelled")
        device.check_homing_leases()

    async def snapshot(*, enforce=True):
        cancelled()
        # One carrier UART serves all nine stand ports and the loader. Queueing
        # a batch ages the earliest interlock sample before the caller sees it.
        states = {a: await device.axis_state(a) for a in all_axes}
        inv = await device.inventory()
        h = await device.focus_interlocks()
        raw_inputs(h, {0})
        valid_inventory(inv)
        for s in states.values():
            idle(s)
        parked = await qualified_turret_detent(device, states["AX05"])
        if parked != cfg["objective_axis_position"]:
            raise RuntimeError(
                "Objective differs from the qualified parked configuration"
            )
        if enforce:
            if any(compact(s) != expected[a] for a, s in states.items()):
                raise RuntimeError("Uncommanded spindle displacement or identity change")
            if custody_state(inv) != custody:
                raise RuntimeError("Loader custody epoch changed")
        return states, h, inv

    async def acquire_optical():
        cancelled()
        op = await device.observe_focus()
        o = op["result"]
        now = time.monotonic_ns()
        previous = receipt.get("last_optical")
        signature = (
            o["uid"],
            o["boot"],
            o["reader_epoch"],
            o["calibration_id"],
            o["scope_id"],
            o["mount_id"],
        )
        required = (
            ref["uid"],
            ref["boot"],
            device.reader_epoch,
            ref["calibration_id"],
            ref["scope_id"],
            ref["mount_id"],
        )
        if not (
            op.get("id")
            and signature == required
            and o["health"] == "healthy"
            and o["state"] in ("edge", "blocked", "clear")
            and 0 <= o["normalized_shadow"] <= 1
            and o["received_monotonic_ns"] <= now <= o["valid_until_monotonic_ns"]
            and (previous is None or o["sequence"] > previous["sequence"])
        ):
            raise RuntimeError(
                "Independent optical sequence is stale, unhealthy, or changed identity"
            )
        receipt["last_optical"] = dict(
            operation_id=op["id"],
            sequence=o["sequence"],
            shadow=o["normalized_shadow"],
            challenge=o["challenge"],
            reader_epoch=o["reader_epoch"],
            boot=o["boot"],
            state=o["state"],
            device_end_us=o["device_end_us"],
            received_monotonic_ns=o["received_monotonic_ns"],
        )
        return receipt["last_optical"].copy()

    async def guard_during(task, pulse_count):
        deadline = (
            time.monotonic() + pulse_count * 0.100 + 3.0
        )  # Hardware-qualified maximum pulse period is 100 ms.
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=0.045)
                if done:
                    break
                cancelled()
                if time.monotonic() > deadline:
                    raise TimeoutError("Finite focus jog exceeded its terminal deadline")
                async with asyncio.timeout(2.0):
                    inv = await device.inventory()
                    h = await device.focus_interlocks()
                raw_inputs(h, {0, index})
                valid_inventory(inv)
                if custody_state(inv) != custody:
                    raise RuntimeError("Custody changed during a focus jog")
            return await task
        except BaseException:
            if not task.done():
                task.cancel()
            async with asyncio.timeout(4.0):
                await asyncio.gather(task, return_exceptions=True)
            raise

    async def stop_unknown():
        if hasattr(device, "stop_homing"):
            await device.stop_homing(axis)
        else:
            ident, client = device.ports[axis]
            await client.stop(
                "Focus home physical outcome uncertain", device_ids=[ident], wait_ms=2500
            )

    async def recover(error, prior, returned):
        info = dict(error=str(error), class_name=type(error).__name__, rail_off_verified=False)

        async def read_rails():
            first = await device.axis_state(axis)
            other = await device.axis_state("AX02" if axis == "AX01" else "AX01")
            h = await device.focus_interlocks()
            off = h["active"] == 0 and all(
                not s["motor_permit"] and 0 <= s["vm_mv"] < 1000 for s in (first, other)
            )
            info.update(
                rail_off_verified=off, spindles=[compact(first), compact(other)], interlocks=h
            )
            return off and all(
                s["reference_valid"] and compact(s) == prior[s["axis"]] for s in (first, other)
            )

        if not returned and getattr(error, "effect", None) == "none":
            try:
                async with asyncio.timeout(1.5):
                    if await read_rails():
                        info["effect"] = "refused_with_unchanged_readbacks"
                        return info
            except Exception as exc:
                info["read_error"] = str(exc)
        info["effect"] = "unknown"
        try:
            await stop_unknown()
        except Exception as exc:
            info["stop_error"] = str(exc)
        try:
            await read_rails()
        except Exception as exc:
            info["read_error"] = str(exc)
        return info

    async def jog(sign, n, phase, before):
        nonlocal inflight, fault_result, bounds, total, last_sign
        states, _, _ = await snapshot()
        latest = await acquire_optical()
        if abs(latest["shadow"] - before["shadow"]) > EDGE_JITTER:
            raise HomeRefused("Stationary optical pose changed between released moves")
        before = latest
        newbounds, newtotal = extend(bounds, total, sign, n, cfg, sign != last_sign)
        pulses = cfg["stage_sign"] * sign * n
        s = states[axis]
        target = s["absolute_pulses"] + pulses
        if n > s["max_move"] or not s["lower"] <= target <= s["upper"]:
            raise ValueError("Jog exceeds gateway travel or per-step bounds")
        stepnum = len(receipt["steps"]) + 1
        if stepnum > 400:
            raise ValueError("Reference search exceeded 400 finite moves")
        movement_key = "focus-" + digest(key + ":" + str(stepnum))[:48]
        req = dict(
            step=stepnum,
            phase=phase,
            key=movement_key,
            pulses=pulses,
            expected_absolute=target,
            before=compact(s),
            bounds_mm=list(newbounds),
            path_bound_mm=newtotal,
            pre_optical=before,
        )
        # Write ahead of the only call that could energize a motor.
        await asyncio.to_thread(
            write, pending, dict(qualification_id=cfg["qualification_id"], key=key, step=req)
        )
        receipt["steps"].append(req)
        inflight = True
        returned = False
        checked = False
        prior = dict(expected)

        def home_check(current, focus_before):
            nonlocal checked
            cancelled()
            r = focus_before["result"]
            if (
                compact(current) != prior[axis]
                or r["reader_epoch"] != device.reader_epoch
                or r["sequence"] <= before["sequence"]
                or r["health"] != "healthy"
                or (stepnum == 1 and r.get("park_state") != "inside")
                or time.monotonic_ns() > r["valid_until_monotonic_ns"]
                or abs(r["normalized_shadow"] - before["shadow"]) > EDGE_JITTER
            ):
                raise HomeRefused("Focus pose changed before releasing this finite jog")
            checked = True

        home_check.require_park = stepnum == 1
        try:
            move = await guard_during(
                asyncio.create_task(
                    device.move(axis, pulses=pulses, key=movement_key, home_check=home_check)
                ),
                n,
            )
            returned = True
            if not checked:
                raise RuntimeError("Gateway omitted the pre-dispatch focus check")
            r = move["result"]
            new = await device.axis_state(axis)
            idle(new)
            delta = new["encoder_edges"] - s["encoder_edges"]
            signed = cfg["encoder_sign"] * delta
            if not (
                move.get("id")
                and move.get("pod_axis") == axis
                and move.get("arguments", {}).get("pulses") == pulses
                and r["hub_port"] == axis
                and r["motor_permit"] is False
                and 0 <= r["vm_off_mv"] < 1000
                and new["absolute_pulses"] == r["absolute_pulses"] == target
                and new["encoder_edges"] == r["encoder_edges"]
                and signed == r["delta_edges"]
                and signed * pulses > 0
                and abs(signed * 75 - pulses * 17) <= 75
            ):
                raise RuntimeError("Signed spindle, finite pulse or rail-release receipt disagreed")
            # InstalledInstrument takes another nonce-bound optical sample before dispatch.
            second = move.get("focus_before", {}).get("result")
            if second and (
                second["reader_epoch"] != device.reader_epoch
                or second["sequence"] <= before["sequence"]
                or abs(second["normalized_shadow"] - before["shadow"]) > EDGE_JITTER
            ):
                raise RuntimeError("Optical pose changed before motor launch")
            expected[axis] = compact(new)
            await snapshot()
            after = await acquire_optical()
            if (after["shadow"] - before["shadow"]) * sign > EDGE_JITTER:
                raise RuntimeError("Optical edge shifted opposite to observed spindle travel")
            req.update(operation_id=move["id"], receipt=r, after=compact(new), post_optical=after)
            bounds, total, last_sign = newbounds, newtotal, sign
            signal(
                "move",
                f"{axis} released after {pulses:+d} pulses",
                step=stepnum,
                phase=phase,
                operation_id=move["id"],
                delta_edges=delta,
                vm_off_mv=r["vm_off_mv"],
                shadow=after["shadow"],
            )
            await asyncio.to_thread(append_step, trace, req)
            pending.unlink()
            inflight = False
            return after
        except BaseException as exc:
            try:
                async with asyncio.timeout(7.0):
                    fault_result = await recover(exc, prior, returned)
            except (Exception, asyncio.CancelledError) as cleanup_error:
                fault_result = {
                    "effect": "unknown",
                    "rail_off_verified": False,
                    "stop_error": str(cleanup_error),
                }
            if fault_result["effect"] == "refused_with_unchanged_readbacks":
                pending.unlink(missing_ok=True)
            raise

    try:
        with lock_scope(scope):
            if attempt.exists():
                raise ValueError("Search key already journaled; inspect its historical receipt")
            unresolved = json.loads(pending.read_text()) if pending.exists() else None
            if unresolved and unresolved["qualification_id"] == cfg["qualification_id"]:
                raise ValueError("A previous motion outcome requires independent recommissioning")
            async with device.held_homing_leases():
                states, h, inv = await snapshot(enforce=False)
                expected = {a: compact(s) for a, s in states.items()}
                baseline = dict(expected)
                custody = custody_state(inv)
                nonce = secrets.token_hex(16)
                requested_at = time.monotonic_ns()
                axes = {a: expected[a] for a in ("AX01", "AX02")}
                readpark = park_witness or device.observe_focus_park
                park = await readpark(nonce, axes)
                check_park(park, nonce, axes, ref, cfg, requested_at)
                await snapshot()
                optical = await acquire_optical()
                receipt.update(
                    status="searching",
                    park=park,
                    initial_spindles=baseline,
                    initial_interlocks=h,
                    loader_custody=custody,
                    initial_optical=optical,
                    prior_unresolved=unresolved,
                )
                await asyncio.to_thread(write, attempt, receipt)
                attempt_owned = True
                if unresolved:
                    os.replace(
                        pending, scope / ("superseded-" + digest(unresolved["key"]) + ".json")
                    )
                signal("status", "Independent station confirmed the marked park band", phase="park")
                phases = (
                    ("clear_before", 1, cfg["coarse_pulses"], lambda v: v <= 0.10),
                    ("dark", -1, cfg["coarse_pulses"], lambda v: v >= 0.90),
                    ("clear_after", 1, cfg["coarse_pulses"], lambda v: v <= 0.10),
                    ("final_edge", -1, cfg["fine_pulses"], lambda v: v >= 0.50),
                )
                for phase, sign, n, reached in phases:
                    while not reached(optical["shadow"]):
                        optical = await jog(sign, n, phase, optical)
                    signal(
                        "status",
                        phase.replace("_", " ") + " observed",
                        phase=phase,
                        shadow=optical["shadow"],
                        sequence=optical["sequence"],
                    )
                await snapshot()
                final = await acquire_optical()
                if final["shadow"] < 0.50 or abs(final["shadow"] - optical["shadow"]) > EDGE_JITTER:
                    raise RuntimeError(
                        "Final independent optical edge did not hold with motor rail released"
                    )
                receipt.update(
                    status="referenced",
                    datum=dict(
                        model_stage_offset_mm=-3.0,
                        edge_threshold=0.50,
                        final_step_max_mm=cfg["fine_pulses"] * cfg["max_mm_per_pulse"]
                        + cfg["stop_allowance_mm"],
                        spindles={a: expected[a] for a in ("AX01", "AX02")},
                        optical=final,
                    ),
                    relative_bounds_mm=list(bounds),
                    path_bound_mm=total,
                )
                await asyncio.to_thread(write, attempt, receipt)
                return receipt
    except BaseException as exc:
        receipt.update(
            status=(
                "indeterminate"
                if inflight and (not fault_result or fault_result["effect"] == "unknown")
                else "not_referenced"
            ),
            error=str(exc),
            recovery=fault_result,
            relative_bounds_mm=list(bounds),
            path_bound_mm=total,
        )
        receipt.pop("datum", None)
        if attempt_owned:
            await asyncio.to_thread(write, attempt, receipt)
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise HomeFault(str(exc), receipt) from exc
