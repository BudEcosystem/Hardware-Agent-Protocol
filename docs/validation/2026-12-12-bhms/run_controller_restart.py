"""Exit whole inspection controllers during a batch. Run with the same SimLab setup as run_legacy_lab.py."""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import secrets
import signal
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from bhms.bridges import OperationJournal
from bhms.client import Client
from bhms.protocol.errors import BhmsError
from bhms.protocol.lookup import LOOKUP_METHOD
from examples.bhms.inspection_agent import Limits, ReviewRequired, approved_programs, inspect, sampling_plan

PARTS = 4
KEYS = ["tare", "zero-0"] + [f"{op}-{i}" for i in range(1, PARTS + 1) for op in ("load", "sample", "route", "zero")]
# Only the simulator supervisor sees this schedule. Restarted controllers receive
# the original job parameters and local directory, never the last completed step.
EXITS = ("load-1", "during", "sample-2", "route-3")
FAULTS = ("before-reservation", "before-send", "missing-store", "changed-job", "changed-limits", "changed-part", "failed-reading")


def devices_for(names):
    return tuple(f"{ns}/{device}" for ns, device in zip(names, ("balance", "meter", "tray"), strict=True))


def scopes(names, batch):
    balance, meter, tray = devices_for(names)
    return ["read", "lease", f"stop:{balance}", f"stop:{meter}", f"stop:{tray}",
            f"invoke:{balance}/tare", f"invoke:{tray}/load", f"invoke:{tray}/route",
            *("programs:run:" + d for d in approved_programs(devices_for(names), batch, PARTS))]


def emit(**fields):
    print(json.dumps(fields), flush=True)


async def host():
    """The worker has no simulator imports. Its private pipe is discarded on exit."""
    config = json.loads(sys.stdin.buffer.readline())
    url, batch, fault = config["url"], config["batch"], config["fault"]
    assert url.startswith("ws://127.0.0.1:") and url.rsplit(":", 1)[1].isdigit()
    async with await Client.connect(url, token=config["token"], strict=True) as client:
        send = client.session.request
        if fault == "before-reservation":
            reserve = OperationJournal._reserve

            def boundary(journal, key, expected, retention):
                if key == batch + "-sample-1":
                    os._exit(86)
                return reserve(journal, key, expected, retention)

            OperationJournal._reserve = boundary

        async def trace(method, params, **options):
            submit = method in ("actions/invoke", "programs/run")
            if submit or method == LOOKUP_METHOD:
                suffix = params["operationKey"].removeprefix(batch + "-")
                if submit and fault == "before-send" and suffix == "sample-1":
                    os._exit(86)
                emit(call="send" if submit else "lookup", key=suffix)
                if submit and suffix == "zero-0":
                    # Force a non-terminal reply from the initial zero check.
                    params = {**params, "waitMs": 0}
            if method == "properties/read":
                assert "resistance" not in params.get("properties", []) and params.get("property") != "resistance"
                prop = (params.get("properties") or [params.get("property")])[0]
                started = time.monotonic()
            if method == "operations/wait":
                emit(call="wait")
            try:
                reply = await send(method, params, **options)
            except BhmsError as error:
                if method == "properties/read":
                    emit(call="state", property=prop, elapsedMs=round(1000 * (time.monotonic() - started)),
                         refusal=error.bhms_code, field=error.field, mayHaveActed=error.may_have_acted)
                raise
            if method == "properties/read":
                observation = (reply.get("observations") or {}).get(prop) or reply.get("observation") or {}
                emit(call="state", property=prop, elapsedMs=round(1000 * (time.monotonic() - started)),
                     ageMs=observation.get("ageMs"), quality=observation.get("quality"))
            if method == "leases/acquire":
                emit(call="acquire", fence=reply["lease"]["fence"])
            if submit or method == LOOKUP_METHOD:
                op = reply.get("operation")
                if op:
                    emit(call="result", key=suffix, identity=op["operationId"], state=op["state"],
                         mayHaveActed=op.get("error", {}).get("mayHaveActed"))
            # An early acknowledgment can leave final completion to operations/wait.
            # Drop the first completed reply for that key before the bridge sees it.
            if fault and (submit or method == "operations/wait"):
                op = reply.get("operation") or {}
                if op.get("operationKey") == batch + "-" + fault and op["state"] == "completed":
                    os._exit(86)
            return reply

        client.session.request = trace
        try:
            result = await inspect(client, config["directory"], batch, config["names"], PARTS,
                                   initialize=config["initialize"], ttl_ms=config["ttl"], limits=Limits(**config["limits"]))
            emit(completed=result)
        except ReviewRequired as exc:
            emit(review=str(exc))
        except sqlite3.Error:
            emit(review="store unavailable")


async def launch(station, url, directory, batch, ttl_ms, *, initialize=False, fault=None, limits=None):
    child = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "--host",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    handle = station.meter.handle_line
    interrupted = []

    def intercept(line):
        value = handle(line)
        if line.strip() == "MEAS:RES?" and not interrupted:
            interrupted.append(station.meter.measurements)
            child.kill()  # the physical sample was taken, the reply is still inside the meter
            if fault == "failed-reading":
                return "INVALID"
        return value

    if fault in ("during", "failed-reading"):
        station.meter.handle_line = intercept
    try:
        params = dict(url=url, token=station.token, names=station.namespaces, batch=batch, directory=str(directory),
                      limits=limits or {}, initialize=initialize, ttl=ttl_ms, fault=fault)
        data, _ = await asyncio.wait_for(child.communicate(json.dumps(params).encode()), 180)
    finally:
        station.meter.handle_line = handle
        if child.returncode is None:
            child.kill()
            await child.wait()
    events = [json.loads(line) for line in data.splitlines()]
    if fault in ("during", "failed-reading"):
        assert interrupted == [1] and child.returncode == -signal.SIGKILL, (
            station.namespaces, fault, interrupted, child.returncode, events[-3:])
    elif fault:
        assert child.returncode == 86, (station.namespaces, fault, child.returncode, events[-3:])
    else:
        assert child.returncode == 0 and events and ("review" in events[-1] or "completed" in events[-1])
    return events


async def check_grants(station, url, batch):
    async with await Client.connect(url, token=station.token, strict=True) as client:
        peer = client.server.principal
        assert set(peer.scopes) == set(scopes(station.namespaces, batch))
        devices = devices_for(station.namespaces)
        program = sampling_plan(devices, batch, 1)
        assert (await client.programs_validate(program, arguments={"label": "check"})).valid
        assert not (await client.programs_validate({**program, "name": "altered"}, arguments={"label": "check"})).valid
        try:
            await client.properties_read(devices[1], "resistance", fresh=True)
        except BhmsError as exc:
            assert exc.bhms_code == "UNAUTHORIZED", exc
        else:
            raise AssertionError("a direct transaction was allowed")
        assert not station.meter.measurements


def keys(events, name):
    return [row["key"] for row in events if row.get("call") == name]


def receipts(events):
    ids = {}
    for row in events:
        if row.get("call") == "result":
            assert ids.setdefault(row["key"], row["identity"]) == row["identity"]
    assert len(set(ids.values())) == len(ids)
    return ids


async def positive(station, url, directory, batch, ttl):
    await check_grants(station, url, batch)
    events, counts = [], []
    for index, failure in enumerate((*EXITS, None, None)):
        trace = await launch(station, url, directory, batch, ttl, initialize=index == 0, fault=failure)
        lookups = keys(trace, "lookup")
        assert lookups == keys(events, "send")
        counts.append(len(lookups))
        events.extend(trace)
        if not failure:
            assert "completed" in trace[-1], (station.namespaces, index, trace[-3:])
            result = trace[-1]["completed"]
            assert result["steps"] == 18 and result["observations"] == 67
            if index == len(EXITS):
                first = result["rows"]
            else:
                assert result["prior"] == 18 and result["rows"] == first
                assert all(row.get("call") in (None, "lookup", "result") for row in trace)
    assert counts == [0, 3, 4, 8, 13, 18]
    assert keys(events, "send") == list(receipts(events)) == KEYS
    fences = [e["fence"] for e in events if e.get("call") == "acquire"]
    assert len(fences) == len(EXITS) + 1 and fences == sorted(set(fences))
    assert [k.removeprefix(batch + "-") for k in OperationJournal(directory / "operations.sqlite").keys()] == KEYS
    station.check(first, label_scans=16)
    totals = Counter(e["call"] for e in events if "call" in e)
    assert totals["send"] == 18 and totals["lookup"] == 46 and totals["acquire"] == 5
    assert totals["wait"] >= 1
    assert totals["result"] == totals["send"] + totals["lookup"] - 1  # the killed meter request had no reply
    return first, counts, fences, totals


async def wait_for_expiry(url, station, ttl):
    async with await Client.connect(url, token=station.token, strict=True) as client:
        async with asyncio.timeout(ttl / 1000 + 5):
            while (await client.leases_list()).leases:
                await asyncio.sleep(.1)


async def control(station, url, directory, batch, ttl, incident):
    fault = incident if incident in ("before-reservation", "before-send", "failed-reading") else "sample-1"
    first = await launch(station, url, directory, batch, ttl, initialize=True, fault=fault)
    await wait_for_expiry(url, station, ttl)
    if incident == "changed-part":
        station.swap()
    if incident == "changed-job":
        batch = secrets.token_hex(12)
    if incident == "missing-store":
        (directory / "operations.sqlite").rename(directory / "unavailable.sqlite")
    previous = (station.scale.measurements, station.meter.measurements)
    limits = {"max_g": 1.52} if incident == "changed-limits" else {}
    retry = await launch(station, url, directory, batch, ttl, limits=limits)
    assert "review" in retry[-1], (incident, retry[-1])
    assert not keys(retry, "send") and not station.decisions and station.loads == [0]
    assert not station.meter.output_on and station.pan.label and station.pan.coupon_g > 0
    assert previous == (station.scale.measurements, station.meter.measurements)
    assert [item.command for item in station.scale.journal.entries] == ["TARE"]
    expected = {
        "before-reservation": ("incomplete operation reservation", 1, 0, 0),
        "before-send": ("bhms_operation STALE", 1, 0, 4),
        "missing-store": ("store unavailable", 4, 3, 0),
        "changed-job": ("job or device contract changed", 4, 3, 0),
        "changed-limits": ("job or device contract changed", 4, 3, 0),
        "changed-part": ("part changed", 4, 3, 4),
        "failed-reading": ("bhms_operation failed", 4, 1, 4),
    }
    reason, mass, resistance, looked_up = expected[incident]
    assert retry[-1]["review"] == reason, (incident, retry[-1])
    assert (mass, resistance) == previous and keys(retry, "lookup") == KEYS[:looked_up]
    assert keys(first, "send") == KEYS[:3 if incident.startswith("before-") else 4]
    assert sum(event.get("call") == "acquire" for event in retry) == int(incident == "changed-part")
    receipts(first + retry)
    unread = [e for e in retry if e.get("call") == "result" and e["state"] == "failed"]
    if incident == "failed-reading":
        assert len(unread) == 1 and unread[0]["key"] == "sample-1" and unread[0]["mayHaveActed"] is True
    else:
        assert not unread
    return {"incident": incident, "reportedPossibleEffect": bool(unread), "review": reason, "massReads": mass, "resistanceReads": resistance,
            "lookups": looked_up, "newCommands": len(keys(retry, "send")), "routed": len(station.decisions)}


async def run(root, count, ttl, negative, output, measurements):
    from run_legacy_lab import commissioned_lab

    accept = Limits().accept
    for mass, side in [(1.45, -math.inf), (1.55, math.inf)]:
        for ohms, direction in [(990, -math.inf), (1010, math.inf)]:
            assert accept(mass, ohms)
            assert not accept(math.nextafter(mass, side), ohms)
            assert not accept(mass, math.nextafter(ohms, direction))

    batches = [secrets.token_hex(12) for _ in range(count)]

    def authorize(index, names):
        return scopes(names, batches[index])

    async with commissioned_lab(root, count, min(7, count), authorize) as (url, stations):
        async with asyncio.TaskGroup() as tasks:
            results = []
            for i, station in enumerate(stations):
                params = (station, url, root / f"job{i}", batches[i], ttl)
                trial = control(*params, FAULTS[i]) if negative else positive(*params)
                results.append(tasks.create_task(trial))
    report = {"stations": count, "devices": count * 3, "leaseMs": ttl, "leasesRemaining": 0}
    if negative:
        report["controls"] = [r.result() for r in results]
    else:
        rows, prefixes, fences, traffic = zip(*(r.result() for r in results), strict=True)
        assert all(p == prefixes[0] for p in prefixes)
        report.update(exits=list(EXITS), processes=len(prefixes[0]) * count, priorLookupsPerLaunch=prefixes[0],
                      grants=fences, observationsPerBatch=67, keys=KEYS, trackedCalls=sum(traffic, Counter()),
                      samples=sum(map(len, rows)), accepted=sum(r[2] for group in rows for r in group),
                      massReads=sum(s.scale.measurements for s in stations),
                      resistanceReads=sum(s.meter.measurements for s in stations),
                      labelScans=sum(s.pan.label_scans for s in stations), loads=sum(len(s.loads) for s in stations),
                      tares=sum(len(s.scale.journal.entries) for s in stations))
        if measurements:
            with measurements.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(["station", "coupon", "true_g", "median_g", "true_ohm", "median_ohm",
                                 "expected_accept", "actual_accept"])
                for s, group in zip(stations, rows, strict=True):
                    for n, ((mass, ohms, ok), (m, r, expected)) in enumerate(zip(group, s.coupons, strict=True), 1):
                        writer.writerow([s.namespaces[2], n, m, mass, r, ohms, expected, ok])
            report["csvSha256"] = hashlib.sha256(measurements.read_bytes()).hexdigest()
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{count} stations, no leases remaining")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    if sys.argv[1:] == ["--host"]:
        asyncio.run(host())
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--stations", type=int, choices=range(1, 33), default=4)
        parser.add_argument("--lease-ms", type=int, default=3000)
        parser.add_argument("--report", type=Path, required=True)
        parser.add_argument("--csv", type=Path)
        parser.add_argument("--negative", action="store_true", help="One station per recovery fault")
        args = parser.parse_args()
        if not 1000 <= args.lease_ms <= 20000:
            parser.error("lease duration must be 1000..20000 ms")
        with TemporaryDirectory() as path:
            asyncio.run(run(Path(path), len(FAULTS) if args.negative else args.stations,
                            args.lease_ms, args.negative, args.report, args.csv))
