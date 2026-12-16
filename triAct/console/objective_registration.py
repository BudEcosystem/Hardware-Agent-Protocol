"""Register barrel-specific nosepiece tokens and guard their continuous seated custody."""

import argparse
import asyncio
from contextlib import AsyncExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
from bhms.client import Client
from bhms.protocol.errors import BhmsError
from . import objective_sensor as sensor
from .micrometer_bench import write_json


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def connect(stack, endpoint, uid, expected_source):
    from .installed import reading

    require(
        endpoint.startswith("unix:"),
        "Objective reader requires a same-host Unix socket",
    )
    client = await stack.enter_async_context(
        await Client.connect(endpoint, strict=True)
    )
    desc = (await client.devices_describe(sensor.DEVICE)).description
    require(
        desc.identity
        and desc.identity.model == "OR1"
        and desc.identity.serial_number == uid
        and await reading(client, sensor.DEVICE, "transport_source") == expected_source,
        "Objective reader USB provenance or board identity differs from registration",
    )
    epoch = await reading(client, sensor.DEVICE, "service_epoch")
    require(
        re.fullmatch("[0-9a-f]{32}", epoch), "Invalid objective reader service epoch"
    )
    return client, epoch


async def _acquire(connection, uid, source, action):
    client, epoch = connection
    nonce = secrets.token_hex(8)
    start = time.monotonic_ns()
    async with asyncio.timeout(1.6):
        op = (
            await client.actions_invoke(
                sensor.DEVICE,
                action,
                {"challenge": nonce},
                operation_key=nonce,
                wait_ms=150,
            )
        ).operation
        while not op.settled:
            op = (await client.operations_wait(op.operation_id, 200)).operation
    if op.state != "completed":
        if action != "observe" and op.error:
            if op.error.bhms_code == "DEADLINE_EXCEEDED":
                raise TimeoutError(op.error.message)
            if op.error.bhms_code == "DEVICE_UNAVAILABLE":
                raise OSError(op.error.message)
        raise ValueError(f"Independent objective witness refused: {op.error}")
    row = op.result
    now = time.monotonic_ns()
    require(
        row["challenge"] == nonce
        and row["uid"] == uid
        and row["source"] == source
        and row["host_boot"] == sensor.host_boot()
        and row["service_epoch"] == epoch
        and start <= row["issued_ns"] <= row["received_ns"] <= now
        and now - row["issued_ns"] <= sensor.TTL_NS
        and 30 <= row["ms"] <= 1000
        and row["ms"] * 1_000_000 - 2_000_000 <= row["received_ns"] - row["issued_ns"]
        and sensor.HEX.fullmatch(row["boot"])
        and int(row["boot"], 16) > 0
        and row["seat_epoch"] >= (1 if action == "observe" else 0)
        and row["seq"] > 0,
        "Stale objective witness or changed hardware/host identity",
    )
    return {"id": op.operation_id, **row}


async def sample(connection, uid, source):
    """Seated-only observation for commissioning, camera attribution and landing."""
    row = await _acquire(connection, uid, source, "observe")
    sensor.decode(row)
    return row


class ProbeError(ValueError):
    """A search must stop; observation holds the correlated raw result when available."""

    def __init__(self, kind, message, observation=None):
        super().__init__(f"Independent objective {kind}: {message}")
        self.kind = kind
        self.observation = observation


def continuous(previous, observed):
    """Require one uninterrupted reader boot, service and electrical monitoring history."""
    if any(
        not previous.get(k) or previous[k] != observed.get(k)
        for k in ("uid", "source", "service_epoch", "host_boot", "boot")
    ):
        raise ProbeError(
            "session", "reader, USB source, boot or service changed", observed
        )
    gen = previous.get("continuity_epoch")
    if (
        type(gen) is not int
        or not 0 <= gen < 0xFFFFFFFF
        or observed.get("continuity_epoch") != gen
    ):
        raise ProbeError(
            "continuity",
            "electrical fault, scan gap or unavailable generation",
            observed,
        )
    if (
        observed["seq"] <= previous["seq"]
        or observed["received_ns"] <= previous["received_ns"]
        or observed["issued_ns"] < previous["received_ns"]
        or observed["seat_epoch"] < previous["seat_epoch"]
    ):
        raise ProbeError(
            "continuity",
            "replayed, overlapping or regressed optical observation",
            observed,
        )
    prior_code = previous.get("objective") or previous.get("candidate_objective")
    current_code = observed.get("objective") or observed.get("candidate_objective")
    if (
        prior_code
        and current_code != prior_code
        and observed["seat_epoch"] == previous["seat_epoch"]
    ):
        raise ProbeError(
            "continuity", "new optical state lacks a witnessed departure", observed
        )


async def _diagnostic(connection, r, action):
    try:
        return await _acquire(connection, r["uid"], r["source"], action)
    except TimeoutError as exc:
        raise ProbeError("timeout", "reader acquisition deadline expired") from exc
    except BhmsError as exc:
        kind = "transport" if exc.bhms_code == "DEVICE_UNAVAILABLE" else "protocol"
        raise ProbeError(kind, exc.message) from exc
    except OSError as exc:
        raise ProbeError("transport", "reader unavailable: " + str(exc)) from exc
    except ValueError as exc:
        raise ProbeError("acquisition", str(exc)) from exc


async def startup(connection, registration_record, previous=None):
    """Read fresh raw identity/depth before requalification, including on a new boot.

    The result never has a certified objective. Pin the first current-boot observation
    through all subsequent diagnostics and the independent final seated observation.
    """
    r = registration_record
    observed = await _diagnostic(connection, r, "startup")
    if not r["registered_utc"] <= time.time() < r["expires_utc"]:
        raise ProbeError("registration", "expired objective registration", observed)
    state, bits, reason, candidate = sensor.startup_state(observed)
    if (state, bits, reason, candidate, None) != (
        observed["state"],
        observed["bits"],
        observed["detail"],
        observed["candidate_objective"],
        observed["objective"],
    ):
        raise ProbeError(
            "integrity", "startup diagnostic disagrees with raw bursts", observed
        )
    if state == "invalid":
        raise ProbeError("optics", reason, observed)
    if candidate and candidate[:-1] not in r["barrels"]:
        raise ProbeError(
            "registration", "candidate lacks this installation's registration", observed
        )
    if previous is not None:
        continuous(previous, observed)
    return observed


async def probe(connection, registration_record, previous):
    """Read a healthy transit or a registered seat during a finite commanded index.

    Start with the immediately preceding live seated sample, and feed each returned
    observation into the next call. An invalid sample never authorizes another step.
    """
    r = registration_record
    observed = await _diagnostic(connection, r, "observe_motion")
    if (
        not r["registered_utc"] <= time.time() < r["expires_utc"]
        or observed["boot"] != r["boot"]
    ):
        raise ProbeError(
            "registration",
            "expired registration or changed physical reader boot",
            observed,
        )
    state, bits, reason = sensor.motion_state(observed)
    if (state, bits, reason) != (
        observed["state"],
        observed["bits"],
        observed["detail"],
    ):
        raise ProbeError(
            "integrity",
            "reported and independently decoded optical words differ",
            observed,
        )
    if state == "invalid":
        raise ProbeError("optics", reason, observed)
    continuous(previous, observed)
    if state == "seated" and observed["objective"][:-1] not in r["barrels"]:
        raise ProbeError(
            "registration",
            "observed barrel lacks this installation's registration",
            observed,
        )
    return observed


def axis_profile(conf):
    axis = conf.get("axes", {}).get("AX05", {})
    settings = axis.get("settings", {})
    require(
        settings and set(settings) <= {x[:-1] for x in sensor.proof.IDS},
        "Optical registration supports the fitted 4×, 10× and 40× dry objectives",
    )
    profile = {"uid": axis["uid"], "boot": axis["boot"], "settings": settings}
    if "seek_radius_pulses" in axis:
        from .turret_seek import dry_route

        radius = axis["seek_radius_pulses"]
        first = next(iter(settings))
        dry_route(settings, first, first, radius)
        profile["seek_radius_pulses"] = radius
    return profile


def cursor(w):
    return {k: w[k] for k in ("uid", "boot", "seat_epoch", "seq", "objective")}


def read_registration(conf, base):
    spec = conf["objective_reader"]
    require(
        isinstance(spec, dict)
        and set(spec) == {"endpoint", "registration", "sha256"}
        and all(isinstance(s, str) and s for s in spec.values()),
        "Supply the objective reader's socket, registration and SHA-256",
    )
    path = (base / spec["registration"]).resolve()
    require(
        re.fullmatch("[0-9a-f]{64}", spec["sha256"]) and digest(path) == spec["sha256"],
        "Objective registration checksum disagrees",
    )
    r = json.loads(path.read_text())
    expected = "fixture" if conf.get("test_fixture") else "hardware-usb"
    require(
        r.get("format") == "triact.objective-register/1"
        and r["source"] == expected
        and r["axis"] == axis_profile(conf)
        and r["camera"] == [conf["camera_id"], conf["camera_serial"]]
        and set(r["barrels"]) == set(r["axis"]["settings"])
        and all(
            isinstance(r[k], str) and r[k].strip()
            for k in ("scope_id", "mount_id", "uid", "boot")
        )
        and r["registered_utc"] <= time.time() < r["expires_utc"],
        "Wrong, incomplete or expired objective registration",
    )
    if "focus_reference" in conf:
        require(
            r["scope_id"] == conf["focus_reference"]["scope_id"],
            "Objective reader belongs to another scope",
        )
    labels = set()
    for setting, barrel in r["barrels"].items():
        w = barrel["witness"]
        require(
            isinstance(barrel["barrel_id"], str)
            and barrel["barrel_id"].strip()
            and barrel["barrel_id"] not in labels
            and w["uid"] == r["uid"]
            and w["boot"] == r["boot"]
            and w["source"] == expected
            and sensor.decode(w) == setting + "x"
            and barrel["pulse_position"] == r["axis"]["settings"][setting],
            "Invalid retained optical identity or barrel registration",
        )
        labels.add(barrel["barrel_id"])
    return {
        "endpoint": spec["endpoint"],
        "digest": spec["sha256"],
        "record": r,
        "state": path.parent / "objective-state.json",
    }


class ObjectiveSeat:
    def __init__(self, cfg, connection):
        self.cfg = cfg
        self.record = cfg["record"]
        self.conn = connection
        self.path = cfg["state"]
        self.lock = (self.path.parent / "objective-state.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.state = json.loads(self.path.read_text())
            require(
                self.state["registration"] == cfg["digest"]
                and self.state["status"] in ("seated", "moving", "quarantined"),
                "Objective state differs from the commissioned registration",
            )
            if self.state["status"] == "moving":
                self.quarantine(
                    "Prior objective change ended without independent seated confirmation"
                )
        except BaseException:
            self.lock.close()
            raise

    def save(self, state):
        # Commit before any motion dispatch. fsync contents and directory so a
        # process/power loss cannot resurrect an older accepted seat.
        with tempfile.NamedTemporaryFile(
            "w", dir=self.path.parent, delete=False
        ) as tmp:
            json.dump(state, tmp, allow_nan=False)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, self.path)
        fd = os.open(self.path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        self.state = state

    def quarantine(self, why, seen=None):
        if self.state["status"] != "quarantined":
            self.save(
                {
                    **self.state,
                    "status": "quarantined",
                    "reason": str(why),
                    "rejected": seen,
                    "utc": time.time(),
                }
            )

    def status(self):
        return {
            "status": self.state["status"],
            "registration": self.cfg["digest"],
            "reason": self.state.get("reason", ""),
        }

    def summary(self, w):
        setting = w["objective"][:-1]
        return {
            **self.status(),
            **cursor(w),
            "barrel_id": self.record["barrels"][setting]["barrel_id"],
            "observation_id": w["id"],
            "source": w["source"],
        }

    def begin(self, goal, *, command=None):
        require(
            self.state["status"] == "seated",
            "Objective optical registration is quarantined",
        )
        self.save(
            {**self.state, "status": "moving", "target": goal, "command": command}
        )

    async def check(
        self, spindle, *, landing=False, candidate=None, direction=None, cancelled=None
    ):
        require(
            self.state["status"] == ("moving" if landing else "seated"),
            "Objective optical registration is quarantined; inspect and re-register the barrel",
        )
        previous = self.state["witness"]
        observed = None
        try:
            observed = await sample(
                self.conn, self.record["uid"], self.record["source"]
            )
            setting = observed["objective"][:-1]
            require(
                self.record["registered_utc"]
                <= time.time()
                < self.record["expires_utc"]
                and observed["boot"] == self.record["boot"]
                and observed["boot"] == previous["boot"]
                and observed["seq"] > previous["seq"],
                "Objective registration, reader boot or sequence changed",
            )
            nominal = self.record["axis"]["settings"].get(setting)
            radius = self.record["axis"].get("seek_radius_pulses", 0)
            position = spindle["absolute_pulses"]
            if cancelled and cancelled():
                raise RuntimeError(
                    "Objective indexing stopped during final optical confirmation."
                )
            if candidate is not None:
                continuous(candidate, observed)
                require(
                    landing
                    and radius
                    and direction in (-1, 1)
                    and observed["seq"] > candidate["seq"]
                    and all(
                        observed[k] == candidate[k]
                        for k in (
                            "objective",
                            "boot",
                            "seat_epoch",
                            "service_epoch",
                            "continuity_epoch",
                        )
                    ),
                    "The independently sensed candidate changed before final confirmation",
                )
            if "continuity_epoch" in previous:
                require(
                    observed.get("continuity_epoch") == previous["continuity_epoch"],
                    "Objective reader reported a break in optical continuity",
                )
            require(
                setting in self.record["barrels"]
                and spindle["reference_valid"]
                and not spindle["motor_permit"]
                and nominal is not None
                and abs(position - nominal)
                <= (radius if candidate is not None or not landing else 0)
                and (landing or position == self.state.get("landing_pulses", nominal)),
                "Optical barrel or physical seat disagrees with the commissioned AX05 position",
            )
            if landing:
                require(
                    setting == self.state["target"]
                    and observed["seat_epoch"] > previous["seat_epoch"],
                    "Requested objective lacks a newly witnessed departure and matching seat",
                )
            else:
                require(
                    observed["objective"] == previous["objective"]
                    and observed["seat_epoch"] == previous["seat_epoch"],
                    "Uncommanded barrel movement or seat release",
                )
            arrivals = dict(self.state.get("arrivals", {}))
            if candidate is not None:
                from .turret_seek import arrival_key

                arrivals[arrival_key(setting, direction)] = position
            witness = cursor(observed)
            if "continuity_epoch" in observed:
                witness["continuity_epoch"] = observed["continuity_epoch"]
            self.save(
                {
                    "registration": self.cfg["digest"],
                    "arrivals": arrivals,
                    "landing_pulses": position,
                    "status": "seated",
                    "witness": witness,
                }
            )
            return observed
        except Exception as exc:
            self.quarantine(str(exc), observed)
            raise ValueError(f"Objective registration quarantined: {exc}") from exc


async def commission(conf, endpoint, uid, scope, mount, barrels, hours, out, ready):
    """Read only. A qualified operator independently places each identified barrel at its fitted detent."""
    from .installed import reading

    axis = axis_profile(conf)
    require(
        set(barrels) == set(axis["settings"])
        and len(set(barrels.values())) == len(barrels)
        and all(isinstance(t, str) and t.strip() for t in barrels.values())
        and 0 < hours <= 24 * 365
        and scope
        and mount,
        "Supply each distinct fitted barrel ID, scope, mount and a finite qualification period",
    )
    require(not out.exists(), "Use a new objective registration directory")
    source = "fixture" if conf.get("test_fixture") else "hardware-usb"
    name = "triact-ax05"
    observed = {}
    last = None
    async with AsyncExitStack() as stack:
        conn = await connect(stack, endpoint, uid, source)
        ports = json.loads(conf["ports"].read_text())
        pod = await stack.enter_async_context(
            await Client.connect(ports[name], strict=True)
        )
        for setting, barrel in barrels.items():
            await ready(setting, barrel)
            lease = (await pod.leases_acquire([name], 6000)).lease.lease_id
            try:
                before = await reading(pod, name, "commissioned_state")
                w = await sample(conn, uid, source)
                after = await reading(pod, name, "commissioned_state")
            finally:
                await pod.leases_release(lease)
            fields = (
                "uid",
                "boot",
                "axis",
                "encoder_edges",
                "reference_valid",
                "motor_permit",
                "absolute_pulses",
                "encoder_evidence",
            )
            require(
                all(before[k] == after[k] for k in fields)
                and before["uid"] == axis["uid"]
                and before["boot"] == axis["boot"]
                and before["axis"] == "AX05"
                and before["reference_valid"]
                and not before["motor_permit"]
                and before["absolute_pulses"] == axis["settings"][setting]
                and before["encoder_evidence"]
                == ("simulated" if source == "fixture" else "measured")
                and w["objective"] == setting + "x",
                "Fitted spindle and independently seated barrel do not match",
            )
            if last:
                require(
                    w["boot"] == last["boot"]
                    and w["seq"] > last["seq"]
                    and w["seat_epoch"] > last["seat_epoch"],
                    "No independent departure between registration positions",
                )
            observed[setting] = {
                "barrel_id": barrel,
                "pulse_position": axis["settings"][setting],
                "spindle": {k: before[k] for k in fields},
                "witness": w,
            }
            last = w
    now = time.time()
    record = {
        "format": "triact.objective-register/1",
        "source": source,
        "uid": uid,
        "boot": last["boot"],
        "axis": axis,
        "scope_id": scope,
        "mount_id": mount,
        "camera": [conf["camera_id"], conf["camera_serial"]],
        "registered_utc": now,
        "expires_utc": now + hours * 3600,
        "barrels": observed,
    }
    out.mkdir(parents=True, exist_ok=False)
    path = out / "registration.json"
    write_json(path, record)
    checksum = digest(path)
    write_json(
        out / "objective-state.json",
        {"registration": checksum, "status": "seated", "witness": cursor(last)},
    )
    return {"endpoint": endpoint, "registration": str(path), "sha256": checksum}


def activate(path, original, binding):
    """Atomically bind a completed registration while preserving a concurrent profile edit."""
    from .installed import read_config

    cfg = json.loads(original)
    cfg["objective_reader"] = binding
    # An advisory lock serializes multiple registration writers across atomic replaces.
    lock = path.with_name(path.name + ".registration-lock")
    with lock.open("a") as guard:
        fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
        if path.read_bytes() != original:
            raise ValueError(
                "The instrument profile changed during registration. The completed record is available separately."
            )
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as file:
            staged = Path(file.name)
            try:
                json.dump(cfg, file, indent=2, allow_nan=False)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
                os.chmod(staged, path.stat().st_mode & 0o777)
                read_config(staged)
                os.replace(staged, path)
                fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                staged.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--instrument", required=True, type=Path)
    p.add_argument("--endpoint", required=True)
    p.add_argument("--uid", required=True)
    p.add_argument("--scope", required=True)
    p.add_argument("--mount", required=True)
    p.add_argument("--barrel", action="append", required=True, metavar="MAG=BARREL_ID")
    p.add_argument("--valid-hours", type=float, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--activate",
        action="store_true",
        help="Bind the verified result in the instrument file for subsequent sessions",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--autonomous",
        action="store_true",
        help="Visit fitted dry stations using an independently observed optical search",
    )
    mode.add_argument(
        "--manual", action="store_true", help="Sample each hand-positioned station"
    )
    a = p.parse_args()
    path = a.instrument.resolve()
    original = path.read_bytes()
    conf = json.loads(original)
    conf["ports"] = (path.parent / conf["ports"]).resolve()
    require(
        type(conf.get("test_fixture", False)) is bool, "Invalid fixture designation"
    )

    async def ready(mag, barrel):
        answer = await asyncio.to_thread(
            input,
            f"Identify {barrel}, place at {mag}× and establish the AX05 datum. Type the physical barrel ID to sample: ",
        )
        require(answer == barrel, "Physical barrel acknowledgment differs")

    labels = dict(v.split("=", 1) for v in a.barrel)
    require(len(labels) == len(a.barrel), "Each magnification must appear once")
    args = (
        conf,
        a.endpoint,
        a.uid,
        a.scope,
        a.mount,
        labels,
        a.valid_hours,
        a.out.resolve(),
    )
    if a.autonomous or (not a.manual and "seek_radius_pulses" in axis_profile(conf)):
        from .objective_enrolment import enrol

        task = enrol(*args)
    else:
        task = commission(*args, ready)
    binding = asyncio.run(task)
    if a.activate:
        activate(path, original, binding)
    print(json.dumps(binding, indent=2))


if __name__ == "__main__":
    main()
