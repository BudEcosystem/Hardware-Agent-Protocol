"""Release one agent lease across a rack of moving native simulators and compare events with actual effects."""
import argparse
import asyncio
import json
import os
import secrets
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import CompactBridge, CompactUpstream, Timing
from bhms.runtime.authority import token_digest
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY, NativeEndpoint, Wire
from bhms.transport import compact as cp
from bhms.transport.stdio import spawn_stdio

BENCH = Path(__file__).resolve().parents[3] / "sdk/c/tests/host/bench.sidecar.json"
MATRIX = {f"axis{i:02}": case for i, case in enumerate(("intact", "lost-ack", "lost-command") * 4)}


async def until(predicate):
    async with asyncio.timeout(12):
        while not predicate():
            await asyncio.sleep(.01)


OUTAGES = {f"axis{i:02}": case for i, case in enumerate(
    ("intact", "brief", "no-start", "lost-permit", "lost-challenge", "outbound", "inbound", "blackout") * 2
)}


async def interrupt(matrix, devices, wires, start, call):
    """Keep the lease and gateway alive. Only the local lab harness can touch the wires."""
    for name, mode in matrix.items():
        wire = wires[name]
        if mode in ("no-start", "brief"):
            wire.drop(TO_DEVICE, 100 if mode == "no-start" else 1, match=lambda m: isinstance(m, cp.RunPermit))
        elif mode == "lost-permit":
            wire.drop(TO_DEVICE, 100, match=lambda m: isinstance(m, cp.RunPermit) and m.round > 1)
        elif mode == "lost-challenge":
            wire.drop(TO_GATEWAY, 100, match=lambda m: isinstance(m, cp.RunChallenge) and m.round > 1)
    ids = dict(zip(matrix, await asyncio.gather(*(start(n) for n in matrix)), strict=True))
    for name, mode in matrix.items():
        if mode not in ("outbound", "inbound", "blackout"):
            continue
        await until(lambda n=name: devices[n].count("MOVE-start") == 1)
        if mode in ("outbound", "blackout"):
            wires[name].hold(TO_DEVICE)
        if mode in ("inbound", "blackout"):
            wires[name].hold(TO_GATEWAY)
    await until(lambda: all(w.sent(cp.RunPermit) for w in wires.values()))
    await asyncio.sleep(.45)
    for name, mode in matrix.items():
        if mode == "lost-permit":
            wire = wires[name]
            wire.inject(TO_DEVICE, wire.sent(cp.RunPermit)[0].wire)
            wire.inject(TO_DEVICE, wire.sent(cp.Invoke)[0].wire)
    # The action log is written before the RESULT reaches the socket. Wait for
    # both before restoring the link so those reports are definitely discarded.
    await until(lambda: all(devices[n].count("MOVE-hold ") == 1 and wires[n].sent(cp.GuardTrip)
                            for n, mode in matrix.items()
                            if mode not in ("intact", "brief", "no-start")))
    # Discard every buffered board report, including the trip and RESULT. Recovery requires a QUERY.
    for wire in wires.values():
        wire.release(TO_DEVICE, deliver=False)
        wire.release(TO_GATEWAY, deliver=False)

    async def check(name):
        op = (await call("bhms_operation", operation_id=ids[name], wait_ms=8000))["operation"]
        wire, board, mode = wires[name], devices[name], matrix[name]
        inv, = wire.sent(cp.Invoke)
        assert inv.message.guarded and inv.session >> 32 and inv.message.fence > 0
        assert all(p.message.fence == inv.message.fence and p.message.handle == inv.message.handle
                   and p.session == inv.session and 0 < p.message.duration_ms <= 750 for p in wire.sent(cp.RunPermit))
        assert not wire.sent(cp.Cancel) and not wire.sent(cp.Hold)
        assert not board.count("MOVE-cancel")
        starts, held, done = (board.count(event) for event in ("MOVE-start", "MOVE-hold ", "MOVE-done"))
        if mode == "no-start":
            assert (starts, held, done) == (0, 0, 0) and op["state"] == "failed" and op["effect"] == "none", op
        elif mode in ("intact", "brief"):
            assert (starts, held, done) == (1, 0, 1) and op["state"] == "completed", op
            assert max(s.message.round for s in wire.sent(cp.RunPermit)) > 1
        else:
            assert (starts, held, done) == (1, 1, 0) and op["state"] == "canceled", op
            trip, = wire.sent(cp.GuardTrip)
            assert trip.message == cp.GuardTrip(inv.message.handle, inv.message.fence, cp.HOLD_REPORTED)
            if mode in ("inbound", "blackout"):
                results = wire.sent(cp.Result)
                assert not trip.delivered and not results[0].delivered
                assert wire.sent(cp.Query) and len(results) >= 2 and results[-1].delivered
        return dict(station=name, fault=mode, started=starts, held=held, completed=done, state=op["state"])

    rows = await asyncio.gather(*(check(n) for n in matrix))
    await call("bhms_lease", operation="release")
    return dict(guardMs=750, devices=len(rows), started=sum(r["started"] for r in rows),
                holds=sum(r["held"] for r in rows), completed=sum(r["completed"] for r in rows), rows=rows)


async def experiment(root, binary, node, expire, guarded=False, outage=False):
    matrix = OUTAGES if outage else MATRIX
    guarded = guarded or outage
    desc = json.loads(BENCH.read_text())
    desc["actions"]["move"]["onLeaseLoss"] = "hold"
    if guarded:
        desc["actions"]["move"]["compact"]["runGuardMs"] = 750
    devices, wires, bridges, upstreams = {}, {}, {}, []
    token = secrets.token_hex(32)
    async with AsyncExitStack() as scope:
        for name in matrix:
            folder = root / name
            folder.mkdir()
            endpoint = NativeEndpoint(binary, folder, "--run-guard" if guarded else "--lease-hold", epoch=True)
            wire = Wire(endpoint, str(folder / "wire.sock"))
            scope.push_async_callback(wire.close)
            await wire.start()
            bridge = CompactBridge(name, wire.url, desc, state_dir=folder / "bridge", require_session_tag=True,
                                   timing=Timing(probe=2, reply=.6, retries=8, poll=.35) if outage else
                                   Timing(probe=.5, reply=.6, hello=.5))
            devices[name], wires[name], bridges[name] = endpoint, wire, bridge
            upstreams.append(UpstreamConfig(name=name, connector=CompactUpstream(bridge)))
        config = GatewayConfig(state_dir=root / "gateway", trust_same_uid=False, upstreams=tuple(upstreams),
                               principals={"agent": {"tokens": [token_digest(token)], "gateway": node,
                                                     "scopes": ["read", "lease", "invoke:*/bench-rig/move"]}})
        gw = await scope.enter_async_context(Gateway(config))
        ws = await gw.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{ws.address[1]}"
        client = await scope.enter_async_context(await Client.connect(url, token=token, strict=True))
        await until(lambda: all(b.ready and (b.hello.run_guard if guarded else b.hello.hold_handle) for b in bridges.values()))
        async with asyncio.timeout(12):
            while len((await client.devices_list()).devices) != len(matrix):
                await asyncio.sleep(.02)
        if node:
            transport = await spawn_stdio(["node", str(Path(__file__).with_name("serve_compact_gateway.mjs"))],
                                          env={"PATH": os.environ["PATH"], "TEST_SIM_URL": url,
                                               "TEST_SIM_TOKEN": token, "TEST_SIM_HOLD": "1"})
            client = await scope.enter_async_context(await Client.from_transport(transport, strict=True))
        agent = AgentBridge(client, session_lease_tool=True)
        scope.push_async_callback(agent.aclose)

        async def call(tool, **kw):
            reply = await agent.call(tool, kw)
            assert not reply.is_error or tool == "bhms_operation" and "operation" in (reply.data or {}), reply.summary
            if tool == "bhms_operation" and not outage and not (guarded and expire):
                assert "HOLD unconfirmed" in reply.summary and "LEASE_EXPIRED" in reply.summary, reply.summary
            return reply.data

        found = {d["deviceId"].split("/")[-2]: d["deviceId"] for d in (await call("bhms_find"))["devices"]}
        assert set(found) == set(matrix)
        resources = [found[n] + "/axis" for n in matrix]
        await call("bhms_lease", operation="acquire", resources=resources, ttl_ms=30000)

        async def start(name):
            op = (await call("bhms_invoke", device_id=found[name], action="move", wait_ms=0,
                             operation_key="sweep-" + name, arguments={"duration_ms": 4000, "target": 8.5}))["operation"]
            assert op["state"] in ("accepted", "dispatching", "running"), op
            return op["operationId"]

        if outage:
            summary = await interrupt(matrix, devices, wires, start, call)
            assert not (await client.leases_list()).leases
            return dict(via="typescript" if node else "python", tools=agent.stats.calls, **summary)

        ids = dict(zip(matrix, await asyncio.gather(*(start(n) for n in matrix)), strict=True))
        await until(lambda: all(d.count("MOVE-start") == 1 for d in devices.values()))
        # Only the harness sees or changes the links. The controller uses tool results and public events.
        for name, fault in matrix.items():
            if fault == "lost-ack":
                wires[name].drop(TO_GATEWAY, match=lambda m: isinstance(m, cp.HoldAck))
            if fault == "lost-command":
                wires[name].drop(TO_DEVICE, match=lambda m: isinstance(m, cp.Hold))
        if expire:
            await call("bhms_lease", operation="renew", ttl_ms=1200)
            # Simulate loss of the controller's background renewal loop only.
            # The gateway timers, links, public event stream and operation lookups stay live.
            agent._session_lease.renewer.cancel()
        else:
            await call("bhms_lease", operation="release")
        if guarded and expire:
            # The board deadline is anchored before the bridge reads the
            # remaining lease time. Either side can report the interruption first.
            await until(lambda: all(d.count("MOVE-hold ") or d.count("MOVE-done") for d in devices.values()))

            async def outcome(name):
                op = (await call("bhms_operation", operation_id=ids[name], wait_ms=8000))["operation"]
                device, wire = devices[name], wires[name]
                assert device.count("MOVE-start") == device.count("MOVE-hold ") == 1
                assert not device.count("MOVE-done") and not wire.sent(cp.Cancel)
                assert len(wire.sent(cp.RunPermit)) > 1
                assert op["state"] == "canceled" or (op["state"] == "failed"
                    and op["error"]["bhmsCode"] == "LEASE_EXPIRED" and op["error"]["mayHaveActed"]), op
                trips = wire.sent(cp.GuardTrip)
                assert len(trips) <= 1
                if trips:
                    assert trips[0].message.status == cp.HOLD_REPORTED
                else:
                    assert wire.sent(cp.HoldAck)[0].message.status == cp.HOLD_REPORTED
                return dict(station=name, fault=matrix[name], state=op["state"], held=1, completed=0,
                            guardTrip=bool(trips), holdSent=bool(wire.sent(cp.Hold)))

            rows = await asyncio.gather(*(outcome(n) for n in matrix))
            assert not (await client.leases_list()).leases
            return dict(via="typescript" if node else "python", leaseEnd="expiry", devices=len(rows),
                        tools=agent.stats.calls, guardMs=750, holds=len(rows), completed=0, rows=rows)

        await until(lambda: all(w.sent(cp.Hold) for w in wires.values()))

        async def check(name):
            op = (await call("bhms_operation", operation_id=ids[name], wait_ms=8000))["operation"]
            assert op["state"] == "failed" and op["error"]["bhmsCode"] == "LEASE_EXPIRED", op
            assert "unconfirmed" in op["error"]["message"] and op["error"]["mayHaveActed"]
            return op

        ended = await asyncio.gather(*(check(n) for n in matrix))
        await until(lambda: all(d.count("MOVE-hold") + d.count("MOVE-done") >= 1 for d in devices.values()))
        async with asyncio.timeout(8):
            while True:
                events = (await client.events_read(types=["device.fault"], limit=100)).events
                faults = [e for e in events if e.data.get("code") == "HOLD_UNCONFIRMED"]
                trips = [e for e in events if e.data.get("code") == "RUN_GUARD_EXPIRED"]
                if len(faults) >= 8 and len(trips) >= (4 if guarded else 0):
                    break
                await asyncio.sleep(.05)
        assert len(trips) == (4 if guarded else 0)
        assert all(e.data["holdReported"] for e in trips)
        assert {(e.device_id, e.operation_id) for e in trips} == {
            (found[n], ids[n]) for n, mode in matrix.items() if guarded and mode == "lost-command"
        }
        assert len(faults) == 8, faults
        assert {(e.device_id, e.operation_id) for e in faults} == {
            (found[n], ids[n]) for n, mode in matrix.items() if mode != "intact"
        }, faults
        rows = []
        for (name, mode), before in zip(matrix.items(), ended, strict=True):
            op = await check(name)
            assert all(op.get(k) == before.get(k) for k in ("operationId", "error", "effect", "result"))
            wire, device = wires[name], devices[name]
            req, = wire.sent(cp.Hold)
            inv, = wire.sent(cp.Invoke)
            assert req.session == inv.session and req.session >> 32 and inv.message.fence > 0
            assert req.message == cp.Hold(0, inv.message.fence, inv.message.handle)
            replies = [s.message for s in wire.sent(cp.HoldAck)]
            assert replies == ([] if mode == "lost-command" else [cp.HoldAck(1, cp.HOLD_REPORTED, inv.message.handle)])
            assert not wire.sent(cp.Cancel) and not device.count("MOVE-cancel")
            assert device.count("MOVE-start") == 1 and device.count("MOVE-hold ") == int(guarded or mode != "lost-command")
            assert device.count("MOVE-done") == int(not guarded and mode == "lost-command")
            assert inv.message.guarded == guarded
            if guarded:
                assert wire.sent(cp.RunPermit)
                assert len(wire.sent(cp.GuardTrip)) == int(mode == "lost-command")
            rows.append(dict(station=name, fault=mode, code=op["error"]["bhmsCode"], immutable=True,
                             faultLinked=any(e.operation_id == ids[name] for e in faults),
                             reported=bool(wire.sent(cp.HoldAck)), held=device.count("MOVE-hold"),
                             completed=device.count("MOVE-done")))
        assert not (await client.leases_list()).leases
        return dict(via="typescript" if node else "python", leaseEnd="expiry" if expire else "release",
                    devices=len(rows), tools=agent.stats.calls,
                    holds=sum(r["held"] for r in rows), completed=sum(r["completed"] for r in rows),
                    unconfirmed=len(faults), rows=rows, **({"guardMs": 750} if guarded else {}))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--expire", action="store_true", help="interrupt background renewals instead of releasing")
    parser.add_argument("--guarded", action="store_true", help="enable board-side guarded motion")
    parser.add_argument("--outage", action="store_true", help="interrupt links during guarded motion with the lease live")
    args = parser.parse_args()
    if args.expire and args.outage:
        parser.error("the outage experiment keeps its lease live")
    with tempfile.TemporaryDirectory() as tmp:
        report = asyncio.run(experiment(Path(tmp), args.binary.resolve(strict=True), args.node, args.expire, args.guarded, args.outage))
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print({k: v for k, v in report.items() if k != "rows"})
