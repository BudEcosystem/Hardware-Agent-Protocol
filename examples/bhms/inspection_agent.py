"""Restartable inspection policy for the simulated BHMS tray, balance and resistance meter.

A trusted operator supplies a unique batch name, station namespaces and a private
directory. Only the job manifest, grant references and operation reservations survive
a controller exit. Rebuild the decisions from the gateway's durable results.
"""
from __future__ import annotations

import asyncio
import fcntl
import math
import secrets
import sqlite3
import statistics
from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from bhms.bridges import AgentBridge, OperationJournal
from bhms.protocol.canonical import digest

CAPABILITIES = ("bhms.balance", "bhms.meter.resistance", "lab.inspection.tray")


class ReviewRequired(RuntimeError):
    """Stop the batch. The operator must reconcile it before any new work."""


def require(condition, reason):
    if not condition:
        raise ReviewRequired(reason)


def sampling_plan(devices, batch, number, *, empty=False):
    """Compile a separate, bounded program for each physical acquisition series."""
    scale, meter, tray = devices
    name = "zero" if empty else "sample"
    steps, output = [], {}

    def read(device, prop, variable, expected=None):
        # All four values are literals. Each program has a distinct digest and
        # each read in the reviewed batch has its own challenge.
        challenge = digest([batch, name, number, variable])[7:39]
        steps.append(dict(kind="read", deviceId=device, property=prop, saveAs=variable, challenge=challenge,
                          fresh=True, maxAgeMs=1000, timeoutMs=2000))
        output[variable] = "${" + variable + "}"
        for field, value in [("quality", "valid"), ("value", expected)]:
            if value is not None:
                steps.append({"kind": "assert", "predicate": {"op": "eq", "left": "${" + variable + "." + field + "}",
                                                             "right": value}, "message": variable + " check failed"})

    read(tray, "loaded", "occupied", not empty)
    if not empty:
        read(tray, "sample_label", "before", "${label}")
    read(scale, "stable", "settled", True)
    if empty:
        read(scale, "mass", "zero")
    else:
        for i in range(3):
            read(scale, "mass", f"mass{i}")
        read(meter, "output_enabled", "initial", False)
        for i in range(3):
            read(meter, "resistance", f"ohm{i}")
        read(meter, "output_enabled", "final", False)
        read(scale, "stable", "still", True)
        read(tray, "sample_label", "after", "${label}")
    fields = {} if empty else {"label": {"type": "string", "minLength": 1, "maxLength": 64}}
    return {"bhmsProgram": "2027-01-15", "name": name, "description": "Inspect one simulated fixture.",
            "input": {"type": "object", "additionalProperties": False, "properties": fields, "required": list(fields)},
            "maxDurationMs": 2000 * len(output), "steps": steps, "output": output}


def approved_programs(devices, batch, count):
    """For the operator. No general program or direct transaction-read grant is needed."""
    for index in range(count + 1):
        yield digest(sampling_plan(devices, batch, index, empty=True))
        if index:
            yield digest(sampling_plan(devices, batch, index))


@dataclass(frozen=True)
class Limits:
    min_g: float = 1.45
    max_g: float = 1.55
    min_ohm: float = 990
    max_ohm: float = 1010

    def accept(self, mass, resistance):
        # Subtracting the nominal mass first rounds both endpoints outside ±0.05.
        return self.min_g <= mass <= self.max_g and self.min_ohm <= resistance <= self.max_ohm


class Inspection:
    def __init__(self, bridge, db, batch, ttl_ms, limits):
        self.bridge, self.db, self.batch, self.ttl_ms = bridge, db, batch, ttl_ms
        self.limits = limits
        self.lease = None
        self.calls = Counter()
        self.epochs, self.sequences = {}, {}
        self.checked = 0
        self.previous = []
        self.index = 0

    async def call(self, tool, **args):
        self.calls[tool] += 1
        result = await self.bridge.call(tool, args)
        if result.is_error or not result.data:
            reason = (result.error or {}).get("bhmsCode") or (result.data or {}).get("operation", {}).get("state")
            raise ReviewRequired(f"{tool} {reason or 'no confirmed result'}")
        return result.data

    async def discover(self, namespaces):
        devices, contracts, self.resources = [], {}, []
        for capability, namespace in zip(CAPABILITIES, namespaces, strict=True):
            found, seen, options = [], set(), {}
            while True:
                page = await self.call("bhms_find", capability=capability, **options)
                found.extend(d for d in page["devices"] if d["deviceId"].split("/", 1)[0] == namespace)
                cursor = page.get("nextCursor")
                if not cursor:
                    break
                require(cursor not in seen, "repeated catalog cursor")
                seen.add(cursor)
                options = {"cursor": cursor}
            require(len(found) == 1 and found[0]["status"] == "online", "station unavailable or ambiguous")
            device = found[0]["deviceId"]
            desc = (await self.call("bhms_describe", device_id=device))["description"]
            devices.append(device)
            contracts[device] = desc["digest"]
            self.resources.extend(desc["resources"])
            if capability == "bhms.meter.resistance":
                prop = desc["properties"]["resistance"]
                require(prop["schema"]["x-bhms-unit"] == "Ohm" and prop["readEffect"] == "transaction"
                        and prop["requiresLease"], "wrong meter contract")
            if capability == "bhms.balance":
                require(desc["properties"]["mass"]["schema"]["x-bhms-unit"] == "g", "wrong balance units")
        self.devices = devices
        return contracts

    def bind(self, contracts, count, journal, initialize):
        # Freeze the procedure as well as the device contracts. An interrupted
        # reservation is evidence of a possible effect, never permission to retry.
        expected = digest({"version": 1, "batch": self.batch, "contracts": contracts, "limits": asdict(self.limits),
                           "programs": list(approved_programs(self.devices, self.batch, count))})
        if initialize:
            with self.db:
                self.db.execute("CREATE TABLE job(digest TEXT NOT NULL)")
                self.db.execute("INSERT INTO job VALUES (?)", (expected,))
                self.db.execute("CREATE TABLE attempts(k TEXT UNIQUE, lease TEXT NOT NULL, fence INTEGER NOT NULL)")
        require(self.db.execute("SELECT digest FROM job").fetchall() == [(expected,)], "job or device contract changed")
        self.previous = self.db.execute("SELECT k, lease, fence FROM attempts ORDER BY rowid").fetchall()
        require([row[0] for row in self.previous] == journal.keys(), "incomplete operation reservation")

    async def acquire(self):
        if self.lease:
            return
        # A dead caller's grant belongs to its principal until expiry. A new
        # process cannot renew or adopt it merely by knowing its ID.
        async with asyncio.timeout(self.ttl_ms / 1000 + 5):
            while active := (await self.call("bhms_lease", operation="list"))["leases"]:
                require(self.previous and len(active) == 1 and
                        (active[0]["leaseId"], active[0]["fence"]) == self.previous[-1][1:], "unexpected active lease")
                await asyncio.sleep(.1)
        self.lease = (await self.call("bhms_lease", operation="acquire", resources=self.resources,
                                      ttl_ms=self.ttl_ms))["lease"]
        require(self.lease["state"] == "active" and set(self.lease["resources"]) == set(self.resources),
                "incomplete station lease")
        if self.previous:
            require(self.lease["fence"] > self.previous[-1][2] and self.lease["leaseId"] != self.previous[-1][1],
                    "old station grant")

    def validate(self, device, prop, nonce, observation):
        obs = observation
        require(obs["challenge"] == nonce and obs["quality"] == "valid" and obs["evidence"] == "simulated"
                and obs["acquiredAt"] and obs["ageMs"] is not None and 0 <= obs["ageMs"] <= 1000,
                "unusable reading")
        require(obs["epoch"] == self.epochs.setdefault(device, obs["epoch"]), "producer epoch changed")
        require(obs["sequence"] > self.sequences.get((device, prop), -1), "non-advancing observation")
        self.sequences[device, prop] = obs["sequence"]
        value = obs["value"]
        if prop in ("mass", "resistance", "remaining"):
            unit = {"mass": "g", "resistance": "Ohm", "remaining": "1"}[prop]
            require(obs.get("unit") == unit and type(value) in (int, float) and math.isfinite(value), "invalid quantity")
        elif prop == "sample_label":
            require(isinstance(value, str) and value, "missing part label")
        else:
            require(type(value) is bool, "invalid state reading")
        return value

    async def live(self, device, prop):
        nonce = secrets.token_hex(16)
        data = await self.call("bhms_read", device_id=device, properties=[prop], challenge=nonce, fresh=True,
                               max_age_ms=1000)
        return self.validate(device, prop, nonce, data["observations"][prop])

    async def check_fixture(self, label, remaining):
        scale, meter, tray = self.devices
        require(await self.live(tray, "remaining") == remaining, "tray count changed")
        require(await self.live(tray, "loaded") == bool(label), "tray occupancy changed")
        if label:
            require(await self.live(tray, "sample_label") == label, "part changed")
        require(not await self.live(meter, "output_enabled"), "meter output is on")
        async with asyncio.timeout(15):
            while not await self.live(scale, "stable"):
                await asyncio.sleep(.1)

    async def step(self, name, remaining, *, action=None, device=None, plan=None, label=None, arguments=None):
        key = f"{self.batch}-{name}"
        arguments = arguments or {}
        if self.index < len(self.previous):
            saved, lease_id, fence = self.previous[self.index]
            require(saved == key, "unexpected journal order")
            reply = await self.call("bhms_operation", operation_key=key, wait_ms=5000)
        else:
            await self.acquire()
            await self.check_fixture(label, remaining)
            lease_id, fence = self.lease["leaseId"], self.lease["fence"]
            with self.db:
                self.db.execute("INSERT INTO attempts VALUES (?,?,?)", (key, lease_id, fence))
            args = dict(operation_key=key, wait_ms=5000, arguments=arguments)
            if plan is not None:
                reply = await self.call("bhms_run_program", program=plan, **args)
            else:
                reply = await self.call("bhms_invoke", device_id=device, action=action, **args)
        op = reply["operation"]
        identity = (op["operationId"], op["requestDigest"])
        try:
            async with asyncio.timeout(30):
                while True:
                    require((op["operationId"], op["requestDigest"]) == identity and op["operationKey"] == key
                            and op["keyOrigin"] == "client" and op["arguments"] == arguments,
                            f"operation changed at {name}")
                    require(op.get("leaseId") == lease_id and op.get("fence") == fence, f"grant changed at {name}")
                    require(not any(h["kind"] == "correction" for h in op.get("history", [])),
                            "operation has a later correction")
                    if op["state"] not in ("accepted", "dispatching", "running"):
                        break
                    # A wait timeout only means the reply arrived before settlement.
                    # Stay on this ID even if the original submit used a key.
                    await asyncio.sleep(.05)
                    op = (await self.call("bhms_operation", operation_id=identity[0], wait_ms=5000))["operation"]
        except TimeoutError as exc:
            raise ReviewRequired(f"still pending at {name}") from exc
        require(op["state"] == "completed", f"unsettled operation at {name}")
        self.index += 1
        if plan is None:
            require(op["kind"] == "action" and op["deviceId"] == device and op["action"] == action, "wrong action")
            return op.get("result")
        require(op["kind"] == "program" and op["programDigest"] == digest(plan), "wrong sample series")
        observations = op["result"]
        require(set(observations) == set(plan["output"]), "incomplete series")
        values = {}
        for read in plan["steps"]:
            if read["kind"] == "read":
                key = read["saveAs"]
                values[key] = self.validate(read["deviceId"], read["property"], read["challenge"], observations[key])
                self.checked += 1
        return values

    async def run(self, count):
        rows = []
        scale, _, tray = self.devices
        await self.step("tare", count, device=scale, action="tare")
        for number in range(count + 1):
            remaining = count - number
            zero = await self.step(f"zero-{number}", remaining, plan=sampling_plan(
                self.devices, self.batch, number, empty=True))
            require(not zero["occupied"] and zero["settled"] and abs(zero["zero"]) < .01, "bad empty reading")
            if number == count:
                break
            part = number + 1
            placement = await self.step(f"load-{part}", remaining, device=tray, action="load")
            label = placement["label"]
            require(isinstance(label, str) and label, "unidentified part")
            values = await self.step(f"sample-{part}", remaining - 1, plan=sampling_plan(self.devices, self.batch, part),
                                     label=label, arguments={"label": label})
            require(values["occupied"] and values["before"] == values["after"] == label and values["settled"]
                    and values["still"] and not values["initial"] and not values["final"], "invalid sample conditions")
            mass = statistics.median(values[f"mass{i}"] for i in range(3))
            resistance = statistics.median(values[f"ohm{i}"] for i in range(3))
            ok = self.limits.accept(mass, resistance)
            await self.step(f"route-{part}", remaining - 1, device=tray, action="route", label=label,
                            arguments={"expected_label": label, "accept": ok})
            rows.append((mass, resistance, ok))
        require(self.index >= len(self.previous), "unaccounted journal entries")
        return {"rows": rows, "observations": self.checked, "calls": dict(self.calls),
                "prior": len(self.previous), "steps": self.index}


async def inspect(client, directory, batch, namespaces, count, *, initialize=False, ttl_ms=3000, limits=Limits()):
    """Commission once with initialize=True. Reopen the same private job directory after any interruption.

    The example assumes a single filesystem with working POSIX locks and a
    separate principal per station. Never initialize a replacement for a lost job.
    """
    directory = Path(directory)
    if initialize:
        directory.mkdir(mode=0o700, exist_ok=False)
    with (directory / "controller.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / "operations.sqlite"
        journal = OperationJournal.create(path, client) if initialize else OperationJournal(path)
        db_path = (directory / "job.sqlite").resolve().as_uri() + ("?mode=rwc" if initialize else "?mode=rw")
        with closing(sqlite3.connect(db_path, uri=True)) as db:
            db.execute("PRAGMA synchronous=FULL")
            bridge = AgentBridge(client, operation_journal=journal, session_lease_tool=True)
            try:
                job = Inspection(bridge, db, batch, ttl_ms, limits)
                contracts = await job.discover(namespaces)
                job.bind(contracts, count, journal, initialize)
                return await job.run(count)
            finally:
                await bridge.aclose()
