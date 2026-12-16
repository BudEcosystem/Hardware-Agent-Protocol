"""Calibrate 12 simulated light integrators through one multi-unit Modbus TCP endpoint."""
import argparse
import asyncio
import json
import secrets
import struct
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from bhms import DeviceServer
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.gateway.config import load_config
from bhms.runtime.authority import token_digest
from node_bridge import NodeBridge
from run_registry_lab import node_gateway

CASES = ("match", "adjacent-high", "adjacent-low", "between", "wrong-value", "wrong-address",
         "wrong-tid", "wrong-function", "refused", "lost-on-target", "lost-adjacent", "lost-far")


class Rack:
    """Independent simulator. One tick is half a millisecond. The counter integrates 50 photons per tick."""

    def __init__(self):
        self.raw = dict.fromkeys(range(1, 13), 12)
        self.writes = {unit: [] for unit in self.raw}
        self.samples = {unit: [] for unit in self.raw}

    def reply(self, unit, code, address, value, tid):
        assert address == 4 and code in (3, 6)
        case = CASES[unit - 1]
        if code == 3:
            assert value == 1
            wrong = case == "wrong-function" and self.writes[unit]
            return tid, struct.pack(">BBH", 4 if wrong else 3, 2, self.raw[unit])
        self.writes[unit].append(value)
        if case == "refused":
            return tid, bytes((0x86, 3))
        offset = {"adjacent-high": 1, "adjacent-low": -1, "lost-adjacent": -1, "lost-far": -4}
        self.raw[unit] = value + offset.get(case, 0)
        if case.startswith("lost-"):
            return None  # connection failure after the write
        return tid + (case == "wrong-tid"), struct.pack(">BHH", 6, address + (case == "wrong-address"),
                                                         value + (case == "wrong-value"))

    async def serve(self, reader, writer):
        try:
            while True:
                tid, protocol, length, unit, code, address, value = struct.unpack(">HHHBBHH", await reader.readexactly(12))
                assert protocol == 0 and length == 6
                response = self.reply(unit, code, address, value, tid)
                if response is None:
                    break
                tx, pdu = response
                writer.write(struct.pack(">HHHB", tx, 0, len(pdu) + 1, unit) + pdu)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    def detector(self, server, unit, slot):
        meter = server.device(slot, name=f"Counter {slot}", capabilities=["lab.counter"], tags=["simulated"])
        meter.report_alive()

        @meter.property(unit="1", evidence="simulated")
        def photons() -> int:
            self.samples[unit].append(self.raw[unit])
            return self.raw[unit] * 50


async def experiment(agent):
    """The agent only sees the public tools. The rack's fault schedule and sample log stay private."""
    pipe = asyncio.Lock()

    async def call(tool, **params):
        if isinstance(agent, NodeBridge):
            async with pipe:
                reply = await agent.call(tool, params)
        else:
            reply = await agent.call(tool, params)
        assert tool == "bhms_run_program" or not reply.is_error, reply.summary
        return reply.structured

    devices = (await call("bhms_find"))["devices"]
    timers, meters = [{d["deviceId"].split("/")[-1]: d["deviceId"] for d in devices if cap in d["capabilities"]}
                      for cap in ("lab.integrator", "lab.counter")]
    assert len(timers) == 12 and timers.keys() == meters.keys()

    views = {d["deviceId"]: (await call("bhms_describe", device_id=d["deviceId"]))["description"] for d in devices}
    resources = [r for timer in timers.values() for r in views[timer]["actions"]["set_exposure"]["resources"]]

    async def station(slot):
        timer, meter = timers[slot], meters[slot]
        action = views[timer]["actions"]["set_exposure"]
        bounds = action["input"]["properties"]["value"]
        assert bounds["x-bhms-unit"] == "ms" and action["completionEvidence"] == "reported"
        target = 10.25 if slot == "s04" else 10
        program = {"bhmsProgram": "2027-01-15", "name": "integrate", "description": "Measure photon count.",
                   "maxDurationMs": 20000, "input": {"type": "object", "properties": {}, "additionalProperties": False},
                   "descriptionDigests": {k: views[k]["digest"] for k in (timer, meter)},
                   "steps": [{"kind": "invoke", "deviceId": timer, "action": "set_exposure", "arguments": {"value": target}},
                             {"kind": "read", "deviceId": meter, "property": "photons", "fresh": True, "saveAs": "sample"}],
                   "output": {"photons": "${sample.value}"}}
        params = {"program": program, "arguments": {}, "operation_key": "trial-" + slot, "wait_ms": 9000}
        result = await call("bhms_run_program", **params)
        op = result.get("operation", {})
        error = result.get("error") or op.get("error") or {}
        again = await call("bhms_run_program", **params)
        if op:
            assert again["replayed"] and again["operation"]["operationId"] == op["operationId"]
        else:
            assert again["error"]["bhmsCode"] == error["bhmsCode"]
        return slot, {"targetMs": target, "incrementMs": bounds.get("multipleOf"), "state": op.get("state", "refused"),
                      "code": error.get("bhmsCode"), "photons": (op.get("result") or {}).get("photons")}

    assert len(set(resources)) == 12
    await call("bhms_lease", operation="acquire", resources=sorted(resources), ttl_ms=30000)
    try:
        return dict(await asyncio.gather(*(station(s) for s in sorted(timers))))
    finally:
        await call("bhms_lease", operation="release")


def configured(root, port, token, units):
    """Materialize the same rack as an operator-owned gateway file and per-unit profiles."""
    tables = [f"""[gateway]
id = "optics"
trust_same_uid = false
[principals.agent]
tokens = ["{token_digest(token)}"]
scopes = ["read", "lease", "programs:run", "invoke:exposure*/*/set_exposure"]
[[upstream]]
name = "detector"
url = "unix:detector.sock"
"""]
    for unit in units:
        slot = f"s{unit:02d}"
        tables.append(f"""[[upstream]]
name = "exposure{unit}"
type = "modbus-tcp"
host = "127.0.0.1"
port = {port}
unit_id = {unit}
profile = "{slot}.toml"
reply_timeout_ms = 600
reconcile_setpoints = true
""")
        (root / f"{slot}.toml").write_text(f"""device_id = "{slot}"
name = "Simulated integrator {slot}"
description = "Simulated photon integrator"
capabilities = ["lab.integrator"]
[[registers]]
name = "exposure"
table = "holding"
address = 4
unit = "ms"
description = "integration time"
scale = 0.5
minimum = 0.5
maximum = 20
writable = true
""")
    path = root / "gateway.toml"
    path.write_text("\n".join(tables))
    return load_config(path)


async def trial(root, args):
    if args.simlab:
        from simlab.adapters import modbus as adapter
    else:
        from bhms.drivers import modbus_tcp as adapter
    rack = Rack()
    async with AsyncExitStack() as stack:
        tcp = await stack.enter_async_context(await asyncio.start_server(rack.serve, "127.0.0.1", 0))
        port = tcp.sockets[0].getsockname()[1]
        servers = {group: DeviceServer("simlab-" + group, state_dir=root / group, policy=gateway_policy())
                   for group in ("exposure", "detector")}
        sources = [] if args.configured else [servers["exposure"]]
        if args.configured:
            del servers["exposure"]
        for unit in rack.raw:
            slot = f"s{unit:02d}"
            rack.detector(servers["detector"], unit, slot)
            if args.configured:
                continue
            reg = adapter.Register("exposure", 4, "holding", "ms", "integration time", scale=.5, minimum=.5,
                                   maximum=20, writable=True)
            profile = adapter.ModbusProfile(slot, f"Integrator {slot}", "Photon integrator", ("lab.integrator",),
                                            (reg,), slave=unit)
            if args.simlab:
                _, link = adapter.build_server(None, profile, "127.0.0.1", port, state_dir=None, into=sources[0], timeout_s=.6)
            else:
                link = adapter.attach_modbus_tcp(sources[0], profile, "127.0.0.1", port, timeout_s=.6, tags=("simulated",),
                                                  reconcile_setpoints=True)
            stack.push_async_callback(link.close)
        upstreams = []
        for group, server in servers.items():
            url = f"unix:{root}/{group}.sock"
            await server.listen(url)
            stack.push_async_callback(server.close)
            upstreams.append(UpstreamConfig(name=group, url=url))
        token = secrets.token_hex(24)
        policy = {"agent": {"tokens": [token_digest(token)], "scopes": ["read", "lease", "programs:run", "invoke:exposure/*/set_exposure"]}}
        if args.node:
            url = await stack.enter_async_context(node_gateway(root, policy, 100, False, groups=servers))
        else:
            if args.configured:
                config = configured(root, port, token, rack.raw)
                sources = [u.connector.server for u in config.upstreams if u.connector]
            else:
                config = GatewayConfig(id="optics", state_dir=root / "gateway", trust_same_uid=False,
                                       principals=policy, upstreams=tuple(upstreams))
            gw = await stack.enter_async_context(Gateway(config))
            ws = await gw.listen("ws://127.0.0.1:0")
            url = f"ws://127.0.0.1:{ws.address[1]}"
        c = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
        if args.node_tools:
            bridge = NodeBridge()
            await bridge.start(url, token, 30000, None, False)
            stack.push_async_callback(bridge.close)
        else:
            bridge = AgentBridge(c, session_lease_tool=True)
            stack.push_async_callback(bridge.aclose)
        rows = await experiment(bridge)
        assert not (await c.leases_list()).leases and not any(s.leases.active() for s in sources)

        def states():
            records = [r for s in sources for r in s.journal.list(principal=None, limit=50)[0]]
            assert len(records) == len({r["deviceId"] for r in records})
            return {r["deviceId"]: (r["state"], r["effect"]) for r in records}

        before = states()
        await asyncio.gather(*(s.reconcile() for s in sources))
        after = states()
        for unit, case in enumerate(CASES, 1):
            slot = f"s{unit:02d}"
            rows[slot].update(case=case, writes=rack.writes[unit], samples=rack.samples[unit], finalTicks=rack.raw[unit],
                              initialAction=before.get(slot), afterReconcile=after.get(slot))
            assert len(rack.samples[unit]) <= 1 and len(rack.writes[unit]) <= 1
        return {"simulated": True, "gateway": "node" if args.node else "python", "records": rows}


def verify(report, original):
    records = list(report["records"].values())
    assert [r["case"] for r in records] == list(CASES)
    for row in records:
        case = row["case"]
        assert row["incrementMs"] == (None if original else .5)
        sampled = case == "match" or original and case in CASES[1:8]
        assert row["samples"] == ([row["finalTicks"]] if sampled else [])
        assert row["photons"] == (50 * row["finalTicks"] if sampled else None)
        if case == "between" and not original:
            assert not row["writes"] and row["code"] == "INVALID_ARGUMENT"
            assert row["initialAction"] is row["afterReconcile"] is None
            continue
        assert row["writes"] == [20]
        if sampled:
            assert row["state"] == "completed"
        elif case in ("refused", "adjacent-low", "adjacent-high"):
            assert row["state"] == "failed" and row["code"] == "DEVICE_FAULT"
        else:
            assert row["state"] == "unknown"
        assert row["initialAction"][0] == row["state"]
        if row["afterReconcile"][0] == "completed":
            assert row["afterReconcile"][1] == "unverified"
            assert original or row["finalTicks"] / 2 == row["targetMs"]
    assert records[9]["afterReconcile"][0] == "completed"
    assert records[10]["afterReconcile"][0] == ("completed" if original else "unknown")
    assert records[11]["afterReconcile"][0] == "unknown"


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--simlab", action="store_true")
    parser.add_argument("--node-tools", action="store_true")
    parser.add_argument("--configured", action="store_true")
    parser.add_argument("--expect-original", action="store_true",
                        help="Check the pre-fix outcomes when loading the original SimLab adapter.")
    config = parser.parse_args()
    if config.configured and (config.simlab or config.node):
        parser.error("--configured uses the Python gateway and the SDK adapter")
    with tempfile.TemporaryDirectory(prefix="bhms-polar-", dir="/tmp") as folder:
        result = asyncio.run(trial(Path(folder), config))
    verify(result, config.expect_original)
    config.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    for record in result["records"].values():
        print(record["case"], record["state"], record["code"], record["samples"], record["afterReconcile"])
