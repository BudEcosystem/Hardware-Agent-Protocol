"""Automatically witness and register a fitted dry turret within its commissioned travel."""

import os
from contextlib import AsyncExitStack
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from . import objective_registration as reg
from .installed import installed_instrument
from .micrometer_bench import write_json
from .turret_seek import arrival_key, find_seat


async def enrol(conf, endpoint, uid, scope, mount, barrels, hours, out):
    axis = reg.axis_profile(conf)
    settings = axis["settings"]
    radius = axis.get("seek_radius_pulses")
    if not radius:
        raise ValueError(
            "Automatic registration requires the surveyed AX05 seek_radius_pulses."
        )
    if (
        set(barrels) != set(settings)
        or len(set(barrels.values())) != len(barrels)
        or not all(
            isinstance(x, str) and x.strip() for x in (*barrels.values(), scope, mount)
        )
        or not 0 < hours <= 24 * 365
    ):
        raise ValueError(
            "Supply the distinct fitted barrel IDs, scope, mount and qualification lifetime."
        )
    out = Path(out).resolve()
    if out.exists():
        raise FileExistsError("Use a new objective registration directory.")
    if "focus_reference" in conf and scope != conf["focus_reference"]["scope_id"]:
        raise ValueError("The focus reference and turret belong to different stands.")
    out.parent.mkdir(parents=True, exist_ok=True)
    source = "fixture" if conf.get("test_fixture") else "hardware-usb"
    started = time.time()
    record = dict(
        format="triact.objective-register/1",
        axis=axis,
        scope_id=scope,
        mount_id=mount,
        camera=[conf["camera_id"], conf["camera_serial"]],
        uid=uid,
        source=source,
        registered_utc=started,
        expires_utc=started + hours * 3600,
        barrels={label: {"barrel_id": barrel} for label, barrel in barrels.items()},
    )
    evidence = []
    async with AsyncExitStack() as stack:
        directory = Path(
            stack.enter_context(tempfile.TemporaryDirectory(dir=out.parent))
        )
        conn = await reg.connect(stack, endpoint, uid, source)
        # Registration establishes a new custody chain from the independently powered reader.
        # Only commissioned motion, carriage and camera identity participate in
        # establishing the new registration. Other optical profiles may still
        # reference the registration being replaced.
        base = {
            k: conf[k]
            for k in (
                "axes",
                "ports",
                "loader",
                "camera_endpoint",
                "camera_serial",
                "camera_id",
                "test_fixture",
            )
            if k in conf
        }
        device = await stack.enter_async_context(
            installed_instrument(base, lambda: False)
        )
        await stack.enter_async_context(device.held_motion_leases())
        ident, _ = device.ports["AX05"]
        lease = device.held_leases[ident]
        state = await device.axis_state("AX05")
        if (
            not state["reference_valid"]
            or state["motor_permit"]
            or not 0 <= state["vm_mv"] < 1000
            or any(
                p - radius < state["lower"] or p + radius > state["upper"]
                for p in settings.values()
            )
        ):
            raise ValueError(
                "The installed motor datum or travel does not cover the surveyed dry route."
            )
        await device.require_clear_carriage()
        previous = initial = await reg.startup(conn, record)
        record["boot"] = initial["boot"]
        center = state["absolute_pulses"]
        nearest = min(settings, key=lambda label: abs(settings[label] - center))
        candidate = initial["candidate_objective"]
        if candidate is not None and (
            candidate[:-1] != nearest or abs(settings[nearest] - center) > radius
        ):
            raise ValueError(
                "The startup barrel code disagrees with the commissioned motor window."
            )
        if (
            not min(settings.values()) - radius
            <= center
            <= max(settings.values()) + radius
        ):
            raise ValueError("The startup rotor is outside the fitted dry arc.")
        group = uuid4().hex
        index = 0

        async def move(delta, _):
            nonlocal state, index
            device.check_homing_leases()
            await device.require_clear_carriage()
            index += 1
            receipt, state = await device.motor_leg(
                "AX05", state["absolute_pulses"], delta, lease, f"{group}-{index}"
            )
            return receipt

        async def probe():
            nonlocal previous
            previous = await reg.probe(conn, record, previous)
            return (
                previous["objective"][:-1] if previous["state"] == "seated" else None
            ), previous

        # Establish a clean depth-low witness even when the reader first powered
        # up already pressed into a token. Move only toward a known dry neighbour.
        ordered = sorted(settings, key=settings.get)
        n = ordered.index(nearest)
        neighbours = ordered[max(0, n - 1) : n] + ordered[n + 1 : n + 2]
        adjacent = min(neighbours, key=lambda label: abs(settings[label] - center))
        direction = 1 if settings[adjacent] > settings[nearest] else -1
        mid = settings[nearest] + direction * (
            (abs(settings[adjacent] - settings[nearest])) // 2
        )
        # An initial transit exactly at the midpoint can already be electrically
        # witnessed; all other starts likewise require a fresh post-release probe.
        while state["absolute_pulses"] != mid:
            remaining = mid - state["absolute_pulses"]
            delta = max(-state["max_move"], min(state["max_move"], remaining))
            leg = await move(delta, 0)
            w = await reg.startup(conn, record, previous=previous)
            previous = w
            if w["candidate_objective"] is not None and (
                w["candidate_objective"][:-1] != nearest
                or abs(state["absolute_pulses"] - settings[nearest]) > radius
            ):
                raise RuntimeError("Unexpected barrel during startup departure.")
            evidence.append(
                {"position": state["absolute_pulses"], "motion": leg, "optics": w}
            )
        if previous is initial:
            previous = await reg.startup(conn, record, previous=previous)
        if (
            previous["state"] != "transit"
            or previous["seat_epoch"] < 1
            or (candidate and previous["seat_epoch"] <= initial["seat_epoch"])
            or previous["departure"] != previous["raw"][-1]
        ):
            raise RuntimeError("Startup lacks an electrically witnessed depth release.")
        first = await find_seat(
            station=nearest,
            origin=None,
            origin_center=mid,
            position=state["absolute_pulses"],
            center=settings[nearest],
            radius=radius,
            lower=state["lower"],
            upper=state["upper"],
            max_move=state["max_move"],
            learned=None,
            move=move,
            probe=probe,
            event=lambda row: None,
        )
        previous = await reg.sample(conn, uid, source)
        reg.continuous(first["witness"], previous)
        if (
            previous["objective"] != nearest + "x"
            or previous["seat_epoch"] != first["witness"]["seat_epoch"]
        ):
            raise RuntimeError(
                "The destination changed during positive startup seat verification."
            )
        provisional = directory / "objective-state.json"
        witness = {
            **reg.cursor(previous),
            "continuity_epoch": previous["continuity_epoch"],
        }
        write_json(
            provisional,
            dict(
                registration=group,
                status="seated",
                witness=witness,
                landing_pulses=state["absolute_pulses"],
                arrivals={
                    arrival_key(nearest, first["direction"]): state["absolute_pulses"]
                },
            ),
        )
        joint = reg.ObjectiveSeat(
            {"state": provisional, "digest": group, "record": record}, conn
        )
        stack.callback(joint.lock.close)
        device.objective_reader = joint
        # The visitor order supplied by the caller defines the ending barrel.
        # Each barrel, including the one at startup, needs a positive normal read.
        visits = []
        for label, barrel in barrels.items():
            motion = await device.objective(int(label))
            state = await device.axis_state("AX05")
            current = await device.seated_objective(state)
            if current["objective"] != label + "x":
                raise RuntimeError(
                    "Final optical registration disagrees with the requested barrel."
                )
            record["barrels"][label] = dict(
                barrel_id=barrel,
                pulse_position=settings[label],
                spindle=state,
                witness=current,
            )
            visits.append(motion)
        record["automatic"] = {
            "initial": initial,
            "departure": evidence,
            "first_landing": first,
            "visits": visits,
        }
        filename = directory / "registration.json"
        write_json(filename, record)
        with filename.open("rb") as registration_file:
            os.fsync(registration_file.fileno())
        checksum = reg.digest(filename)
        joint.save({**joint.state, "registration": checksum})
        # Never advertise a partial directory. Reserve the destination exclusively
        # so two commissioning processes cannot replace one another's output.
        out.mkdir(exist_ok=False)
        try:
            os.replace(directory, out)
        except BaseException:
            out.rmdir()
            raise
        parent = os.open(out.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    return {
        "endpoint": endpoint,
        "registration": str(out / "registration.json"),
        "sha256": checksum,
    }
