"""Closed-loop incoming inspection with two SCPI simulators and a native BHMS fixture.
Run at the repository root in the SimLab test environment. All links are local.
"""

import argparse
import asyncio
import csv
import json
import secrets
import statistics
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from bhms.bridges import AgentBridge, OperationJournal
from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import Gateway, UpstreamConfig, load_config
from bhms.gateway.compact_bridge import gateway_policy
from bhms.runtime.authority import token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.server import DeviceServer
from bhms.server.context import DeviceFault
from bhms.testing.memory import connect_in_process
from examples.bhms.hifi_lab.wire_instruments import LaserTrimDutPhysics, ScpiSmuServer
from simlab.instruments.scpi_balance import ScpiBalanceInstrument
from simlab.scene import BENCH
from simlab.twins.balance import BalanceModel
from simlab.world import World
from node_bridge import LostReply, NodeBridge

PROFILES = Path("examples/bhms/scpi_profiles").resolve()
# Mass in grams, resistance in ohms, expected disposition. Hidden from the controller.
COUPONS = [(1.500, 1000, True), (1.600, 1000, False), (1.480, 976, False), (1.528, 1007, True)]


class Pan(BalanceModel):
    coupon_g = 0.0
    fixture_stable_at = 0.0
    label = ""
    label_scans = 0
    route_mismatches = 0

    def settled(self):
        # Retain the fixture's original 12 s settling period as well as the cell's own check.
        return super().settled() and self.world.time_s >= self.fixture_stable_at - 1e-9

    def true_gross_g(self):
        return 12.0 + self.coupon_g  # fixed empty fixture and the selected coupon


def fixture(server, world, pan, resistor, coupons, timers):
    decisions, loads = [], []
    device = server.device("tray", capabilities=["lab.inspection.tray"], resources=["tray"],
                           description="Simulated coupon feeder. Load the next sample then record its disposition.")
    device.report_alive()
    occupied = False

    def settle():
        # Model a changing reading independently of tray command acknowledgement.
        # Never run all 6,000 physics steps inline on the gateway's event loop.
        pan.settled()
        pan.fixture_stable_at = world.time_s + 12.0
        timers.create_task(world.until(pan.fixture_stable_at))

    @device.property(evidence="simulated")
    def loaded() -> bool:
        return occupied

    @device.property(evidence="simulated")
    def sample_label() -> str:
        """Read the label of the part currently in the fixture."""
        pan.label_scans += 1
        return pan.label

    @device.property(evidence="simulated", unit="1")
    def remaining() -> int:
        return len(coupons) - len(decisions) - int(occupied)

    @device.action(effect="reversible", idempotency="relative", requires_lease=True, max_duration_ms=1000)
    def load(ctx) -> {"label": str}:  # noqa: F821
        nonlocal occupied
        if occupied or len(decisions) >= len(coupons):
            raise DeviceFault("no free position or no more coupons", effect="none", proof="feeder idle")
        pan.coupon_g, resistor.base_ohm, _ = coupons[len(decisions)]
        loads.append(len(decisions))
        occupied = True
        pan.label = secrets.token_hex(12)
        settle()
        return {"label": pan.label}

    @device.action(effect="reversible", idempotency="relative", requires_lease=True, max_duration_ms=1000)
    def route(ctx, accept: bool, expected_label: str):
        nonlocal occupied
        if not occupied:
            raise DeviceFault("position empty", proof="feeder idle", effect="none")
        # Check again at actuation. An earlier observation cannot guard the
        # interval between measurement and command execution.
        if pan.label != expected_label:
            pan.route_mismatches += 1
            raise DeviceFault("sample label changed", proof="feeder idle", effect="none")
        decisions.append(accept)
        pan.label = ""
        occupied, pan.coupon_g = False, 0.0
        settle()
        return {}

    return decisions, loads


async def commission(operator, expected):
    """The test operator approves only the specific simulator identity on each configured port."""
    prefix = DISCOVERY_EXT_ID + "/candidates/"
    items = (await operator.request(prefix + "scan", {}))["candidates"]
    assert {c["candidateId"] for c in items} == set(expected)
    for item in items:
        cid = item["candidateId"]
        report = await operator.request(prefix + "inspect", {"candidateId": cid})
        assert report["profileMatched"] and report["untrustedIdentity"] == expected[cid]
        fp = report["candidate"]["scpi"]["bindingFingerprint"]
        request = {"candidateId": cid, "expectedFingerprint": fp, "upstreamName": cid,
                   "remember": True, "trustTier": "commissioned-bounded"}
        form = await operator.request(prefix + "commission", request)
        response = {"requestState": form["elicitation"]["requestState"], "action": "accept",
                    "data": {"approved": True, "confirm_fingerprint": fp}}
        result = await operator.request(prefix + "commission", {**request, "_meta": {ELICITATION_META_KEY: response}})
        assert result["commissioned"]


class SampleChanged(Exception):
    """The part under test no longer matches the original load."""


def expired_stability(result, args, scale, description):
    """Only a rejected passive status poll can be sampled again under the same freshness requirement."""
    error = result.structured.get("error") or {}
    return (result.is_error and args.get("device_id") == scale and args.get("properties") == ["stable"]
            and description["properties"]["stable"]["readEffect"] == "none"
            and error.get("bhmsCode") == "STALE" and error.get("field") == "maxAgeMs"
            and error.get("mayHaveActed") is False)


async def inspect_batch(invoke, namespaces, ttl_ms, calls):
    """The controller sees only BHMS tools, instrument contracts and acceptance ranges."""
    async def call(tool, **args):
        calls[tool] += 1
        result = await invoke(tool, args)
        if result.is_error and tool == "bhms_invoke" and args["action"] == "route":
            op = (result.data or {}).get("operation", {})
            if (op.get("state") == "failed" and op.get("effect") == "none"
                    and op.get("error", {}).get("bhmsCode") == "DEVICE_FAULT"
                    and op.get("operationKey") == args["operation_key"] and op.get("action") == "route"):
                raise SampleChanged("route")
        if tool == "bhms_read" and expired_stability(result, args, scale, descriptions[0]):
            return None
        if result.is_error or not result.data:
            raise RuntimeError(f"{tool} failed. {result.summary} {result.data}")
        return result.data

    epochs, sequences = {}, {}

    async def read(device, name):
        nonce = secrets.token_hex(16)
        data = await call("bhms_read", device_id=device, properties=[name], fresh=True,
                          max_age_ms=1000, challenge=nonce)
        if data is None:
            # No usable evidence. wait_stable issues a new challenge under its existing timeout.
            return None
        obs = data["observations"][name]
        assert obs["quality"] == "valid" and obs["evidence"] == "simulated"
        assert obs["challenge"] == nonce and obs["acquiredAt"] and 0 <= obs["ageMs"] <= 1000
        assert obs["epoch"] == epochs.setdefault(device, obs["epoch"])
        assert obs["sequence"] > sequences.get((device, name), -1)
        sequences[device, name] = obs["sequence"]
        if name in ("stable", "loaded", "output_enabled"):
            assert type(obs["value"]) is bool
        elif name == "sample_label":
            assert isinstance(obs["value"], str) and obs["value"]
        else:
            assert obs["unit"] == {"resistance": "Ohm", "mass": "g", "remaining": "1"}[name]
        return obs["value"]

    async def wait_stable(device):
        async with asyncio.timeout(15):
            while not await read(device, "stable"):
                await asyncio.sleep(.1)

    async def act(device, name, key, **args):
        params = dict(device_id=device, action=name, arguments=args, operation_key=key, wait_ms=2000)
        op = (await call("bhms_invoke", **params))["operation"]
        assert op["state"] == "completed"
        if name == "tare":
            assert op["effect"] != "verified"
            again = await call("bhms_invoke", **params)
            assert again["replayed"] and again["operation"]["operationId"] == op["operationId"]
        return op

    # The bridge pages candidate IDs separately from the mounted device catalog.
    # A partial page is insufficient even if both requested IDs happen to be on it.
    candidates = {}
    offset = 0
    while True:
        page = await call("bhms_candidates", offset=offset)
        for item in page["candidates"]:
            cid = item["candidateId"]
            if cid in candidates:
                raise RuntimeError("candidate list changed during discovery")
            candidates[cid] = item
        if "nextOffset" not in page:
            break
        if not offset < page["nextOffset"] == len(candidates):
            raise RuntimeError("candidate pagination did not advance")
        offset = page["nextOffset"]
    assert len(candidates) == page["total"]
    approved = {cid for cid, c in candidates.items() if c.get("hasScpiProfile") and c["status"] == "commissioned"}
    assert set(namespaces[:2]) <= approved
    resources, devices, descriptions = [], [], []
    capabilities = ("bhms.balance", "bhms.meter.resistance", "lab.inspection.tray")
    for capability, namespace in zip(capabilities, namespaces, strict=True):
        found, seen, options = [], set(), {}
        while True:
            page = await call("bhms_find", capability=capability, **options)
            found.extend(page["devices"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
            if cursor in seen:
                raise RuntimeError("repeated device catalog cursor")
            seen.add(cursor)
            options = {"cursor": cursor}
        device, = [dev for dev in found if dev["deviceId"].split("/", 1)[0] == namespace]
        devices.append(device["deviceId"])
        desc = (await call("bhms_describe", device_id=devices[-1]))["description"]
        descriptions.append(desc)
        resources.extend(desc["resources"])
    scale, meter, tray = devices
    assert descriptions[0]["properties"]["mass"]["schema"]["x-bhms-unit"] == "g"
    r = descriptions[1]["properties"]["resistance"]
    assert r["schema"]["x-bhms-unit"] == "Ohm" and r["requiresLease"]

    async def acquire():
        lease = (await call("bhms_lease", operation="acquire", resources=resources, ttl_ms=ttl_ms))["lease"]
        assert lease["state"] == "active" and set(lease["resources"]) == set(resources)
        return lease

    async def recover_load(key, original):
        # The restarted tool host reopens its original on-disk journal. Resolve
        # the key and check the previous grant before considering any new work.
        op = (await call("bhms_operation", operation_key=key, wait_ms=2000))["operation"]
        assert op["state"] == "completed" and op["operationKey"] == key
        assert op["deviceId"] == tray and op["action"] == "load" and op["arguments"] == {}
        assert op["leaseId"] == original["leaseId"] and op["fence"] == original["fence"]
        async with asyncio.timeout(ttl_ms / 1000 + 10):
            while held := (await call("bhms_lease", operation="list"))["leases"]:
                assert [item["leaseId"] for item in held] == [original["leaseId"]]
                await asyncio.sleep(.2)
        for device, previous in zip(devices, descriptions, strict=True):
            live = (await call("bhms_describe", device_id=device))["description"]
            assert live["digest"] == previous["digest"]
        replacement = await acquire()
        assert replacement["leaseId"] != original["leaseId"] and replacement["fence"] > original["fence"]
        return replacement, op

    lease = await acquire()
    rows = []
    try:
        assert not await read(tray, "loaded")
        await wait_stable(scale)
        await act(scale, "tare", "tare-empty")
        assert abs(await read(scale, "mass")) < 0.01
        while remaining := await read(tray, "remaining"):
            try:
                placement = await act(tray, "load", f"load-{remaining}")
            except LostReply:
                previous, lease = lease, None
                lease, placement = await recover_load(f"load-{remaining}", previous)
            assert await read(tray, "loaded")
            label = placement["result"]["label"]
            if await read(tray, "sample_label") != label:
                raise SampleChanged("gap")
            await wait_stable(scale)
            mass = statistics.median([await read(scale, "mass") for _ in range(3)])
            assert not await read(meter, "output_enabled")
            resistance = statistics.median([await read(meter, "resistance") for _ in range(3)])
            assert not await read(meter, "output_enabled")
            accept = 1.45 <= mass <= 1.55 and 990 <= resistance <= 1010
            await act(tray, "route", f"route-{remaining}", accept=accept, expected_label=label)
            assert not await read(tray, "loaded")
            await wait_stable(scale)
            assert abs(await read(scale, "mass")) < 0.01
            rows.append((mass, resistance, accept))
        status = await call("bhms_lease", operation="status")
        assert status["active"] and status["leaseId"] == lease["leaseId"]
    finally:
        if lease is not None:
            released = (await call("bhms_lease", operation="release"))["lease"]
            assert released["leaseId"] == lease["leaseId"] and released["state"] == "released"
    return rows


class Balance(ScpiBalanceInstrument):
    """Each simulator on this bench has a distinct serial number."""

    measurements = 0

    def execute(self, line):
        if line.strip() == "MEAS:MASS?":
            self.measurements += 1
        return self.identity if line.strip() == "*IDN?" else super().execute(line)


class Meter(ScpiSmuServer):
    measurements = 0

    def handle_line(self, line):
        if line.strip() == "MEAS:RES?":
            self.measurements += 1
        return self.identity if line.strip() == "*IDN?" else super().handle_line(line)


@dataclass
class Station:
    server: DeviceServer
    pan: Pan
    scale: Balance
    meter: Meter
    coupons: list
    decisions: list
    loads: list
    namespaces: tuple[str, str, str]
    token: str

    recovery: dict | None = None

    async def serve(self):
        return await connect_in_process(self.server.rpc)

    async def inspect(self, url, ttl_ms, host, journal, resume_host, swap_at=None):
        calls, renewals = Counter(), 0
        nodes, python = [], []
        async with AsyncExitStack() as stack:
            async def connect(kind, interrupt=False):
                if kind == "node":
                    node = NodeBridge()
                    nodes.append(node)
                    stack.push_async_callback(node.close)
                    await node.start(url, self.token, ttl_ms, journal, interrupt)
                    return node
                client = await stack.enter_async_context(await Client.connect(url, token=self.token, strict=True))
                renew = client.leases_renew

                async def count_renewal(lease_id, ttl, **options):
                    nonlocal renewals
                    result = await renew(lease_id, ttl, **options)
                    assert result.lease.lease_id == lease_id and result.lease.ttl_ms == ttl == ttl_ms
                    renewals += 1
                    return result

                client.leases_renew = count_renewal
                bridge = AgentBridge(client, session_lease_tool=True, discovery_tool=True,
                                     operation_journal=OperationJournal(journal) if journal else None)
                stack.push_async_callback(bridge.aclose)
                python.append(bridge)
                return bridge

            agent = await connect(host, interrupt=bool(journal))

            async def invoke(tool, args):
                nonlocal agent
                if swap_at == "route" and tool == "bhms_invoke" and args["action"] == "route":
                    self.swap()
                try:
                    result = await agent.call(tool, args)
                except LostReply:
                    assert journal and self.recovery is None and agent.interrupted
                    self.recovery = dict(station=self.namespaces[2], hostExit=agent.process.returncode,
                                         action=args["action"], key=args["operation_key"], resumeHost=resume_host)
                    agent = await connect(resume_host)
                    raise
                if self.recovery and not result.is_error:
                    if swap_at == "gap" and tool == "bhms_lease" and args["operation"] == "list" and not result.data["leases"]:
                        self.swap()
                    # Check the ID against the old process only after read-only key lookup.
                    if tool == "bhms_operation":
                        op = result.data["operation"]
                        self.recovery.update(sameOperation=op["operationId"] == nodes[0].interrupted,
                                             originalFence=op["fence"])
                    if tool == "bhms_lease" and args["operation"] == "acquire":
                        self.recovery["replacementFence"] = result.data["lease"]["fence"]
                return result

            try:
                rows = await inspect_batch(invoke, self.namespaces, ttl_ms, calls)
            except SampleChanged as changed:
                if not swap_at or str(changed) != swap_at:
                    raise
                assert self.recovery["sameOperation"] and self.loads == [0] and not self.decisions
                assert calls.total() == sum(n.calls for n in nodes) + sum(b.stats.calls for b in python)
                saved = OperationJournal(journal).keys()
                assert saved == ["tare-empty", "load-4"] + (["route-4"] if swap_at == "route" else [])
                self.recovery["journalKeys"] = len(saved)
                assert self.pan.label_scans == 1 and self.pan.route_mismatches == int(swap_at == "route")
                assert self.scale.measurements == (1 if swap_at == "gap" else 4)
                assert self.meter.measurements == (0 if swap_at == "gap" else 3)
                assert not self.meter.output_on and self.pan.label and self.pan.coupon_g > 0
                assert [entry.command for entry in self.scale.journal.entries] == ["TARE"]
                return [], calls, renewals + sum(n.renewals for n in nodes)
            if swap_at:
                raise AssertionError("a different part was routed under the original inspection")
            assert calls.total() == sum(n.calls for n in nodes) + sum(b.stats.calls for b in python)
            if journal:
                assert self.recovery["sameOperation"]
                saved = OperationJournal(journal).keys()
                assert saved == [
                    "tare-empty", *(f"{action}-{i}" for i in range(len(rows), 0, -1) for action in ("load", "route"))]
                self.recovery["journalKeys"] = len(saved)
            return rows, calls, renewals + sum(n.renewals for n in nodes)

    def swap(self):
        # A different part with identical electrical and mass characteristics.
        # This intervention is outside the lease protocol.
        assert self.pan.label and self.loads == [0]
        self.pan.label = secrets.token_hex(12)

    def check(self, rows, *, label_scans=None):
        assert self.pan.label_scans == (len(rows) if label_scans is None else label_scans)
        assert not self.pan.route_mismatches and not self.pan.label
        assert self.decisions == [item[2] for item in self.coupons]
        assert self.loads == list(range(len(self.coupons)))
        assert all(row[2] is decision for row, decision in zip(rows, self.decisions, strict=True))
        assert self.scale.measurements == 1 + 4 * len(self.coupons)
        assert self.meter.measurements == 3 * len(self.coupons)
        assert not self.meter.output_on and not self.meter.scpi_errors and self.pan.coupon_g == 0
        assert [entry.command for entry in self.scale.journal.entries] == ["TARE"]
        for i, ((m, r, ok), (m0, r0, _)) in enumerate(zip(rows, self.coupons, strict=True), 1):
            assert abs(m - m0) <= 0.01 and abs(r - r0) < 0.2
            print(f"{self.namespaces[2]} {i}: {m:.3f} g, {r:.3f} Ohm, {'accepted' if ok else 'rejected'}")


@asynccontextmanager
async def commissioned_lab(path, count, page_size, agent_scopes=None):
    """Start, commission and restart the simulated gateway, then check all grants at exit."""
    expected, stations, upstreams = {}, [], []
    config = path / "gateway.toml"
    settings = [f"""[gateway]
state_dir = "gateway"
[discovery]
scpi_profiles = ["{PROFILES / 'balance.json'}", "{PROFILES / 'meter.json'}"]
usb_serial_dir = "empty"
"""]
    async with AsyncExitStack() as stack, asyncio.TaskGroup() as timers:
        for index in range(count):
            world = World(BENCH, seed=6 + index, attach_arm=False)
            pan, resistor = Pan(world), LaserTrimDutPhysics(seed=8821 + index)
            scale, meter = Balance(world, pan), Meter(resistor)
            scale.identity = f"SIMLAB,BALANCE-220,SN{index+1:04d},1.0"
            meter.identity = f"BUD-INSTRUMENTS,SMU-2450-SIM,SN{4219+index:06d},1.4.2"
            # Supply the controller only the operator's grouping of namespaces by station.
            # The profile loader has no mapping of endpoints to instrument models.
            names = (f"scpi-b{index}", f"scpi-a{index}", f"feed{index}")
            b, a, feed = names
            expected[b], expected[a] = scale.identity, meter.identity
            token = secrets.token_urlsafe()
            server = DeviceServer(feed, policy=gateway_policy(), state_dir=path / feed)
            shift = index % len(COUPONS)
            coupons = COUPONS[shift:] + COUPONS[:shift]
            decisions, loads = fixture(server, world, pan, resistor, coupons, timers)
            await server.start()
            stack.push_async_callback(server.close)
            for instrument, name in ((meter, a), (scale, b)):
                port = await instrument.start()
                stack.push_async_callback(meter.close if instrument is meter else scale.stop)
                settings.append(f"""[[discovery.scpi]]
id = "{name.removeprefix('scpi-')}"
host = "127.0.0.1"
port = {port}
""")
            scopes = (agent_scopes(index, names) if agent_scopes else
                      ["read", "lease", f"invoke:{a}/meter/resistance", f"stop:{a}/meter",
                       f"invoke:{feed}/tray/*", f"stop:{feed}/tray", f"invoke:{b}/balance/tare", f"stop:{b}/balance"])
            settings.append(f"""[principals.controller{index}]
tokens = ["{token_digest(token)}"]
scopes = {json.dumps(scopes)}
""")
            station = Station(server, pan, scale, meter, coupons, decisions, loads, names, token)
            stations.append(station)
            upstreams.append(UpstreamConfig(name=feed, connector=station.serve))

        config.write_text("\n".join(settings))

        def gateway():
            return Gateway(replace(load_config(config), upstreams=tuple(upstreams), max_page_size=page_size))

        async with gateway() as gw, await Client.from_transport(await connect_in_process(gw.rpc)) as operator:
            feeds, cursor = [], None
            while True:
                page = await operator.devices_list(cursor=cursor)
                feeds.extend(d.device_id for d in page.devices)
                cursor = page.next_cursor
                if not cursor:
                    break
            assert len(feeds) == len(set(feeds)) == count
            await commission(operator, expected)
            assert all(not station.scale.journal.entries for station in stations)

        async with gateway() as gw:
            listener = await gw.listen("ws://127.0.0.1:0")
            url = f"ws://127.0.0.1:{listener.address[1]}"
            yield url, stations
            async with await Client.from_transport(await connect_in_process(gw.rpc)) as operator:
                assert not (await operator.leases_list()).leases
            for upstream in gw.upstreams.values():
                assert not (await upstream.call("leases/list", {}))["leases"]
            assert len(gw.upstreams) == 3 * count


async def run(path, count, csv_path, *, page_size=500, ttl_ms=20000, report_path=None,
              controller="python", interrupt=False, swap_at=None):
    async with commissioned_lab(path, count, page_size) as (url, stations):
        results, hosts = [], []
        async with asyncio.TaskGroup() as tasks:
            for index, station in enumerate(stations):
                use_node = controller == "node" or (controller == "mixed" and index % 2 == 0)
                hosts.append("node" if use_node else "python")
                journal = path / "agent.sqlite" if interrupt and index == 0 else None
                resume = "python" if controller == "mixed" else "node"
                results.append(tasks.create_task(station.inspect(url, ttl_ms, hosts[-1], journal, resume, swap_at)))
        calls, records, renewals = Counter(), [], []
        for station, result in zip(stations, results, strict=True):
            rows, tools, renewed = result.result()
            calls.update(tools)
            renewals.append(renewed)
            if swap_at:
                assert not rows
                continue
            station.check(rows)
            for i, ((mass, ohm, ok), (true_mass, true_ohm, expected_ok)) in enumerate(
                    zip(rows, station.coupons, strict=True), 1):
                records.append([station.namespaces[2], i, true_mass, mass, true_ohm, ohm, expected_ok, ok])
        if csv_path:
            with csv_path.open("w", newline="", encoding="utf-8") as output:
                writer = csv.writer(output, lineterminator="\n")
                writer.writerow(["station", "coupon", "true_g", "median_g", "true_ohm", "median_ohm",
                                 "expected_accept", "actual_accept"])
                writer.writerows(records)
        report = {"stations": count, "devices": 3 * count, "pageSize": page_size,
                  "toolCalls": calls, "leaseMs": ttl_ms, "renewals": renewals,
                  "samples": len(records), "accepted": sum(row[-1] for row in records),
                  "massReads": sum(s.scale.measurements for s in stations),
                  "resistanceReads": sum(s.meter.measurements for s in stations),
                  "tares": sum(len(s.scale.journal.entries) for s in stations), "leasesRemaining": 0}
        if controller != "python":
            report["hosts"] = hosts
            report["loads"] = sum(len(s.loads) for s in stations)
            report["labelScans"] = sum(s.pan.label_scans for s in stations)
            if swap_at:
                report.update(swapAt=swap_at, routed=len(stations[0].decisions), occupied=bool(stations[0].pan.label),
                              routeMismatches=stations[0].pan.route_mismatches)
            if interrupt:
                assert stations[0].recovery
                report["recovery"] = stations[0].recovery
        if report_path:
            report_path.write_text(json.dumps(report, indent=2) + "\n")
        if swap_at:
            print(f"Swap at {swap_at} detected. Inspection suspended. No parts routed.")
        print(f"{3*count} devices, {calls.total()} tool calls, one tare per balance, no outstanding leases")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled to check simulated evidence.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=int, default=4, choices=range(1, 33))
    parser.add_argument("--csv", type=Path, help="Write readings and independent simulator truth to this file.")
    parser.add_argument("--page-size", type=int, default=500, help="Gateway catalog page size")
    parser.add_argument("--lease-ms", type=int, default=20000, help="Agent session lease duration")
    parser.add_argument("--report", type=Path, help="Write per-tool counts and observed lease renewals")
    parser.add_argument("--controller", choices=["python", "node", "mixed"], default="python",
                        help="Agent bridge for the inspection policy. Mixed alternates Node and Python.")
    parser.add_argument("--interrupt", action="store_true",
                        help="Exit the first Node host after loading. Reopen in Python for mixed, in Node for node.")
    parser.add_argument("--swap-at", choices=["gap", "route"],
                        help="Single-station negative control. Replace the part after expiry or just before routing.")
    args = parser.parse_args()
    if args.swap_at and (not args.interrupt or args.stations != 1):
        parser.error("--swap-at needs --interrupt and --stations 1")
    if args.interrupt and args.controller == "python":
        parser.error("--interrupt needs a node or mixed controller")
    if not 1 <= args.page_size <= 500 or not 1000 <= args.lease_ms <= 600000:
        parser.error("page size must be 1..500 and lease duration 1000..600000 ms")
    with TemporaryDirectory() as directory:
        asyncio.run(run(Path(directory), args.stations, args.csv, page_size=args.page_size,
                        ttl_ms=args.lease_ms, report_path=args.report, controller=args.controller,
                        interrupt=args.interrupt, swap_at=args.swap_at))
