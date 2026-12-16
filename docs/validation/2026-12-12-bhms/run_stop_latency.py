"""Send authenticated stops over an independent socket while the target's WAL sync is held."""
import argparse
import asyncio
import json
import os
import secrets
import tempfile
import threading
import time
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

from bhms import DeviceServer, Policy, token_digest
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.protocol.errors import BhmsError

# Ordinals count only the selected store's fdatasync calls after the fixture is armed.
SYNC = {"lease": 1, "action": 1, "accept": 1, "initial": 2, "dispatch": 3, "checkpoint": 4, "child": 5}


def program(uid):
    return {"bhmsProgram": "2027-01-15", "name": "scan", "description": "Read a reference then expose",
            "input": {"type": "object", "properties": {}, "additionalProperties": False},
            "maxDurationMs": 15000, "resumable": True,
            "steps": [{"kind": "read", "deviceId": uid, "property": "level", "fresh": True, "saveAs": "ref"},
                      {"kind": "invoke", "deviceId": uid, "action": "expose", "arguments": {}}]}


async def trial(work, target, phase, stall, inline=False):
    """The stop sender has its own event loop so it can send even if the server loop freezes."""
    agent, supervisor = secrets.token_hex(24), secrets.token_hex(24)
    uid = "bench/meter" if target == "gateway" else "meter"
    scopes = ["read", "lease", "programs:run", f"invoke:{uid}/expose", f"stop:{uid}"]
    policy = {"agent": {"tokens": [token_digest(agent)], "scopes": scopes},
              "monitor": {"tokens": [token_digest(supervisor)], "scopes": [f"stop:{uid}"]}}
    options = {"async_sync": False} if inline else {}  # measure normal defaults unless running the control
    server = DeviceServer("meter", state_dir=work, policy=Policy(policy) if target == "server" else gateway_policy(),
                          **options)
    dev = server.device("meter", resources=["meter"])
    dev.report_alive()
    events = []
    ready, entered = threading.Event(), threading.Event()
    stamps = {}
    count = 0
    real = os.fdatasync

    def delay(fd):
        nonlocal count
        if fd == selected_fd:
            count += 1
            if count == SYNC[phase]:
                stamps["entered"] = time.monotonic_ns()
                entered.set()
                time.sleep(stall)
                real(fd)
                stamps["released"] = time.monotonic_ns()
                return
        real(fd)

    @dev.property(evidence="simulated", unit="lx")
    def level() -> float:
        events.append("reference")
        return 7

    @dev.action(effect="reversible", idempotency="absolute", max_duration_ms=2000, requires_lease=phase == "action")
    async def expose(ctx):
        events.append("expose")

    @dev.on_stop(evidence="reported", max_duration_ms=1000)
    def quiesce(ctx):
        stamps["handler"] = time.monotonic_ns()
        events.append("stop")

    async def interrupt():
        async with await Client.connect(url, token=supervisor, strict=True) as client:
            ready.set()
            if not await asyncio.to_thread(entered.wait, 5):
                raise RuntimeError(f"did not hit {phase} barrier")
            stamps["sent"] = time.monotonic_ns()
            reply = await client.stop("interrupt measurement", device_ids=[uid], wait_ms=2000)
            stamps["reply"] = time.monotonic_ns()
            stopped, = reply.stops
            return stopped.outcome, len(stopped.revoked_leases)

    async with AsyncExitStack() as stack:
        stack.push_async_callback(server.close)
        host = server
        if target == "gateway":
            addr = f"unix:{work}/device.sock"
            await server.listen(addr)
            config = GatewayConfig(state_dir=work, trust_same_uid=False, principals=policy, **options,
                                   upstreams=(UpstreamConfig(name="bench", url=addr),))
            host = await stack.enter_async_context(Gateway(config))
        listener = await host.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        original = host.rpc._handlers["stop"]

        async def receive(params, ctx):
            stamps["received"] = time.monotonic_ns()
            return await original(params, ctx)

        host.rpc.register("stop", receive)
        selected_fd = host.store._wal()
        async with await Client.connect(url, token=agent, strict=True) as client:
            if phase == "action":
                lease = (await client.leases_acquire([uid], 10000)).lease.lease_id
            sender = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(interrupt())))
            if not await asyncio.to_thread(ready.wait, 5):
                await sender
                raise RuntimeError("monitor did not connect")
            with patch("os.fdatasync", delay):
                try:
                    if phase == "lease":
                        result = (await client.leases_acquire([uid], 10000)).lease.state
                    elif phase == "action":
                        result = (await client.actions_invoke(uid, "expose", {}, lease_id=lease,
                                                              operation_key="acquire", wait_ms=5000)).operation.state
                    else:
                        result = (await client.programs_run(program=program(uid), arguments={}, operation_key="scan",
                                                            wait_ms=5000)).operation.state
                except BhmsError as exc:
                    if not entered.is_set():
                        sender.cancel()
                        raise
                    result = exc.bhms_code
                outcome, revoked = await sender
            remaining = len((await client.leases_list()).leases)
        if not stamps["entered"] <= stamps["sent"] < stamps["released"]:
            raise RuntimeError("monitor did not submit during the injected stall")
        return {"target": target, "phase": phase, "events": events, "stop": outcome,
                "result": result, "revoked": revoked, "remaining": remaining,
                **{key + "Ms": round((stamps[key] - stamps["sent"]) / 1e6, 3)
                   for key in ("received", "handler", "reply", "released")}}


def check(row):
    """The order matters. No arbitrary millisecond cutoff qualifies a stop path."""
    if not (0 <= row["receivedMs"] <= row["handlerMs"] <= row["replyMs"] < row["releasedMs"]):
        raise AssertionError(f"stop failed to preempt journal sync: {row}")
    phase = row["phase"]
    expected = {
        "lease": "FENCED", "action": "DEVICE_UNAVAILABLE" if row["target"] == "gateway" else "canceled",
    }.get(phase, "canceled")
    events = ["reference", "stop"] if phase in ("checkpoint", "child") else ["stop"]
    if (row["events"] != events or row["stop"] != "confirmed" or row["result"] != expected
            or row["revoked"] != int(phase == "action") or row["remaining"] != 0):
        raise AssertionError(f"incorrect interruption outcome: {row}")


async def main(args):
    rows = []
    for _ in range(args.repeat):
        for target in args.target or ("server", "gateway"):
            for phase in args.phase or SYNC:
                with tempfile.TemporaryDirectory(prefix="bhms-slow-") as root:
                    rows.append(await trial(Path(root), target, phase, args.stall_ms / 1000, args.inline))
    return {"stallMs": args.stall_ms, "inline": args.inline, "trials": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", action="append", choices=("server", "gateway"))
    parser.add_argument("--phase", action="append", choices=SYNC)
    parser.add_argument("--stall-ms", type=int, default=350)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--check", action="store_true", help="Require the stop reply before the barrier returns.")
    parser.add_argument("--inline", action="store_true", help="Control run with async_sync disabled.")
    args = parser.parse_args()
    if min(args.repeat, args.stall_ms) <= 0:
        parser.error("repeat and stall-ms must be positive")
    report = asyncio.run(main(args))
    print(json.dumps(report, indent=2))
    if args.check:
        for row in report["trials"]:
            check(row)
