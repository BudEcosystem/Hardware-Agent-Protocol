"""Relay level observations across twelve pairs of native C MCU simulators through BHMS tools."""
import argparse
import asyncio
import json
import os
import secrets
import tempfile
from contextlib import AsyncExitStack
from itertools import product
from pathlib import Path

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import CompactBridge, CompactUpstream, Timing
from bhms.runtime.authority import token_digest
from bhms.testing.compact_endpoint import TO_DEVICE, NativeEndpoint, Wire
from bhms.transport import compact as cp
from bhms.transport.stdio import spawn_stdio

BENCH = Path(__file__).resolve().parents[3] / "sdk/c/tests/host/bench.sidecar.json"
MATRIX = list(product(("stable", "persistent", "volatile"), ("default", "bounded", "batch", "fresh")))


class StaleRead(Exception):
    """No usable measurement. Only the passive experiment can try again on a new session."""


async def until(check):
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(.005)


async def experiment(root, binary, *, node=False, silent=False, legacy=False):
    devices, links, peers, upstreams = {}, {}, {}, []
    token = secrets.token_hex(32)
    async with AsyncExitStack() as scope:
        for i, (fault, _) in enumerate(MATRIX):
            for role in ("source", "copy"):
                name = f"{role}{i:02}"
                folder = root / name
                folder.mkdir()
                device = NativeEndpoint(binary, folder, epoch=role == "copy" or fault != "volatile")
                wire = Wire(device, str(folder / "wire.sock"))
                scope.push_async_callback(wire.close)
                await wire.start()
                bridge = CompactBridge(name, wire.url, BENCH, state_dir=folder / "bridge",
                                       require_session_tag=not legacy,
                                       timing=Timing(probe=.12, reply=.25, hello=.3))
                devices[name], links[name], peers[name] = device, wire, bridge
                upstreams.append(UpstreamConfig(name=name, connector=CompactUpstream(bridge)))
        config = GatewayConfig(state_dir=root / "gateway", trust_same_uid=False, upstreams=tuple(upstreams),
                               principals={"agent": {"tokens": [token_digest(token)], "gateway": node,
                                                     "scopes": ["read", "invoke:*/bench-rig/set_level"]}})
        gw = await scope.enter_async_context(Gateway(config))
        ws = await gw.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{ws.address[1]}"
        client = await scope.enter_async_context(await Client.connect(url, token=token, strict=True))
        await until(lambda: all(p.ready for p in peers.values()))
        assert all(p.hello.tagged == (not legacy) for p in peers.values())
        async with asyncio.timeout(10):
            while len((await client.devices_list()).devices) != len(devices):
                await asyncio.sleep(.02)
        if node:
            transport = await spawn_stdio(["node", str(Path(__file__).with_name("serve_compact_gateway.mjs"))],
                                          env={"PATH": os.environ["PATH"], "TEST_SIM_URL": url, "TEST_SIM_TOKEN": token})
            client = await scope.enter_async_context(await Client.from_transport(transport, strict=True))
        agent = AgentBridge(client)

        async def call(name, **kw):
            reply = await agent.call(name, kw)
            if name == "bhms_read" and reply.is_error:
                # Python can fail the whole batch. Node can return failures per member.
                errors = [reply.error] if reply.error else list((reply.data or {}).get("errors", {}).values())
                if errors and all(e["bhmsCode"] == "STALE" and not e.get("mayHaveActed") for e in errors):
                    raise StaleRead(reply.summary)
                raise AssertionError((reply.summary, errors))
            assert not reply.is_error, reply.summary
            return reply.data

        found = {d["deviceId"].split("/")[-2]: d["deviceId"] for d in (await call("bhms_find"))["devices"]
                 if "bhms.test.compact" in d["capabilities"]}
        assert set(found) == set(devices)

        async def write(name, counts):
            op = (await call("bhms_invoke", device_id=found[name], action="set_level", operation_key="set-" + name,
                             arguments={"value": counts / 10}))["operation"]
            assert op["state"] == "completed" and op["result"] == {"writes": 1}
            assert devices[name].count("SET ") == devices[name].count(f"SET {counts} ") == 1

        async def sample(name, how):
            params = {"default": {}, "bounded": {"max_age_ms": 30000},
                      "batch": {"max_age_ms": 30000}, "fresh": {"fresh": True}}[how]
            if how == "batch":
                data = await call("bhms_read", device_id=found[name], properties=["level", "temp"], **params)
                obs = data["observations"]["level"]
            else:
                obs = (await call("bhms_read", device_id=found[name], property="level", **params))["observation"]
            assert obs["quality"] == "valid" and obs["evidence"] == "reported"
            return {k: obs[k] for k in ("epoch", "sequence", "value")}

        async def station(i, fault, how):
            source, target = f"source{i:02}", f"copy{i:02}"
            wire, bridge = links[source], peers[source]
            # Only the harness schedules faults. The controller sees the public tool replies.
            initial = 211 + 10 * i
            await write(source, initial)
            start = await sample(source, "fresh")
            assert start["value"] == initial
            epoch, incarnation = bridge.epoch, bridge.incarnation
            events = {"device_id": found[source], "types": ["device.epoch"]}
            cursor = (await client.events_read(**events)).cursor if node or silent else None

            async def wait_for_reset():
                async with asyncio.timeout(10):
                    while True:
                        page = await client.events_read(after=cursor, **events)
                        assert not page.gap
                        if page.events:
                            return
                        await asyncio.sleep(.01)

            if fault == "volatile" and silent:
                fault = "silent"
                await wire.reboot()  # no observed disconnect and the boot number repeats
            elif fault != "stable":
                if fault == "volatile":
                    await wire.sever()  # signal loss even if the boot counter will repeat
                await wire.reboot()
                await until(lambda: bridge.ready and bridge.incarnation != incarnation)
                assert (bridge.epoch == epoch) == (fault == "volatile")
                # The outer gateway can still be processing the reset after the inner link is ready.
                if node:
                    await wait_for_reset()
            reads = len(wire.sent(cp.Read, TO_DEVICE))
            refused = False
            try:
                observed = await sample(source, how)
            except StaleRead:
                if fault != "silent":
                    raise
                # Both declared properties are passive. No target command was submitted.
                assert devices[target].count("SET ") == 0
                await wait_for_reset()
                refused = True
                observed = await sample(source, how)
            acquisitions = len(wire.sent(cp.Read, TO_DEVICE)) - reads
            await write(target, observed["value"])
            copied = await sample(target, "fresh")
            actual = await sample(source, "fresh")
            assert copied["value"] == observed["value"]
            assert actual["value"] == (initial if fault == "stable" else 0)
            if fault == "silent":
                assert bridge.epoch == epoch and (bridge.incarnation != incarnation) == refused
            return dict(**({"staleBeforeRecovery": refused} if fault == "silent" else {}),
                        reset=fault, read=how, initial=start, observed=observed, current=actual,
                        acquisitions=acquisitions, relayed=copied["value"], correct=copied["value"] == actual["value"])

        rows = await asyncio.gather(*(station(i, *params) for i, params in enumerate(MATRIX)))
        tagged = sum(bool(s.session >> 32) for w in links.values() for s in w.sent(cp.Invoke, TO_DEVICE))
        assert tagged == (0 if legacy else 24)
        return dict(**({} if legacy else {"taggedInvokes": tagged}),
                    devices=len(found), tools=agent.stats.calls, writes=sum(d.count("SET ") for d in devices.values()),
                    incorrect=sum(not row["correct"] for row in rows), rows=rows)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--node", action="store_true", help="mount the Python lab through a TypeScript gateway")
    parser.add_argument("--silent", action="store_true", help="omit link loss for the four volatile sources")
    parser.add_argument("--legacy", action="store_true", help="exercise the untagged Compact v2 fallback")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        report = asyncio.run(experiment(Path(tmp), args.binary.resolve(strict=True), node=args.node,
                                        silent=args.silent, legacy=args.legacy))
    if args.node:
        report["via"] = "typescript"
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print({key: value for key, value in report.items() if key != "rows"})
    if report["incorrect"] or report["writes"] != report["devices"]:
        raise SystemExit("Unexpected relay values or write count. See the saved report.")
    for row in report["rows"]:
        if row["reset"] != "stable" and row["observed"]["epoch"] == row["initial"]["epoch"]:
            raise SystemExit("A reset reused the observation epoch. See the saved report.")
