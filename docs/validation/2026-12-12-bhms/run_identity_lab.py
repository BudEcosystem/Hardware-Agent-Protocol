"""Measure simulated transmission across two gateways and retire two of four channels during an outage."""
import argparse
import asyncio
import json
import os
import secrets
import ssl
import tempfile
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from pathlib import Path

from bhms import DeviceServer, Policy, token_digest
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import Gateway, load_config
from bhms.runtime.auth_enterprise import generate_test_mtls_pki
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.testing.memory import connect_in_process
from bhms.transport.stdio import spawn_stdio

CHANNELS = {"dark": 5, "blank": 405, "sample": 255, "control": 105}
REPLACED = ("sample", "control")
SCOPES = ["read", "invoke:*/meter/expose"]


def meter(root, name, policy, counts, *, with_stop=False):
    server = DeviceServer(name + "-server", state_dir=root / name, policy=policy)
    dev = server.device("meter", resources=["sensor"], tags=["simulator"])
    dev.report_alive()
    reading = 0

    @dev.action(effect="reversible", idempotency="relative", resources=["sensor"], max_duration_ms=2000)
    async def expose(ctx):
        nonlocal reading
        counts[name] += 1
        reading = 0 if name == "spare" else CHANNELS[name]
        return {}

    @dev.property(unit="lx", evidence="simulated")
    def illuminance() -> int:
        return reading

    if with_stop and name == "control":
        @dev.on_stop(evidence="reported", max_duration_ms=500)
        def close_shutter(ctx):
            with (root / "stops").open("a") as log:
                print(name, file=log)

    return server


@asynccontextmanager
async def node_meters(root, pki):
    env = {"PATH": os.environ["PATH"], "TEST_LAB_DIR": str(root),
           "TEST_CERT": str(pki["server_cert"]), "TEST_KEY": str(pki["server_key"])}
    proc = await asyncio.create_subprocess_exec(
        "node", str(Path(__file__).with_name("serve_identity_meters.mjs")), env=env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )
    try:
        urls = json.loads(await asyncio.wait_for(proc.stdout.readline(), 10))
        assert set(urls) == {"sample", "blank"}
        yield proc, urls
    finally:
        proc.stdin.close()
        try:
            assert await asyncio.wait_for(proc.wait(), 5) == 0
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise


async def commission(operator, name, pin):
    method = DISCOVERY_EXT_ID + "/candidates/commission"
    params = {"candidateId": name, "upstreamName": name, "trustTier": "commissioned-bounded",
              "expectedFingerprint": pin, "remember": True}
    report = await operator.request(DISCOVERY_EXT_ID + "/candidates/inspect", {"candidateId": name})
    assert report["quarantined"] and [d["deviceId"] for d in report["devices"]] == ["meter"]
    form = await operator.request(method, params)
    response = {"requestState": form["elicitation"]["requestState"], "action": "accept",
                "data": {"approved": True, "confirm_fingerprint": pin}}
    result = await operator.request(method, {**params, "_meta": {ELICITATION_META_KEY: response}})
    assert result["commissioned"] and result["candidate"]["remembered"]


@asynccontextmanager
async def controller(kind, root, phase, pin):
    if kind == "node":
        env = {"PATH": os.environ["PATH"], "TEST_LAB_DIR": str(root), "TEST_PHASE": phase, "TEST_PIN": pin}
        command = ["node", str(Path(__file__).with_name("serve_identity_lab.mjs"))]
        async with await Client.from_transport(await spawn_stdio(command, env=env), strict=True) as client:
            yield client
        return
    token = secrets.token_hex(24)
    config = replace(load_config(root / "gateway.toml"),
                     principals={"agent": {"tokens": [token_digest(token)], "scopes": SCOPES}})
    async with Gateway(config) as gateway:
        async with await Client.from_transport(await connect_in_process(gateway.rpc)) as operator:
            if phase == "initial":
                for name in CHANNELS:
                    await commission(operator, name, pin)
            else:
                rows = (await operator.request(DISCOVERY_EXT_ID + "/candidates/list", {}))["candidates"]
                assert {r["candidateId"] for r in rows if r["status"] == "suspended"} == set(REPLACED)
                if phase == "reviewed":
                    for name in REPLACED:
                        removed = await operator.request(DISCOVERY_EXT_ID + "/upstreams/remove", {"upstreamName": name})
                        assert removed["removed"]
                        await commission(operator, name, pin)
        listener = await gateway.listen("ws://127.0.0.1:0")
        async with await Client.connect(f"ws://127.0.0.1:{listener.address[1]}", token=token, strict=True) as client:
            yield client


async def trial(client, kind, phase, count, original):
    assert client.server.principal.id == "agent" and set(client.server.principal.scopes) == set(SCOPES)
    bridge = AgentBridge(client)
    calls, blocked, readings, retries = [], {}, {}, {}

    async def call(tool, **params):
        calls.append(tool)
        result = await bridge.call(tool, params)
        if result.is_error:
            raise RuntimeError(f"{tool} failed: {result.summary}")
        return result.data

    try:
        found = await call("bhms_find")
        visible = sorted(d["deviceId"] for d in found["devices"] if d.get("status") == "online")
        for name in CHANNELS:
            ns = "reviewed-" + name if kind == "node" and phase == "reviewed" and name in REPLACED else name
            device = ns + "/meter"
            request = dict(device_id=device, action="expose", arguments={}, operation_key=f"{kind}-{phase}-{name}")
            before = count(name)
            if phase == "interrupted" and name in REPLACED:
                assert device not in visible
                calls.append("bhms_invoke")
                result = await bridge.call("bhms_invoke", request)
                assert result.is_error and count(name) == before
                blocked[name] = result.error["bhmsCode"]
                assert blocked[name] in {"UNKNOWN_DEVICE", "DEVICE_UNAVAILABLE"}
                continue
            assert device in visible, (device, found)
            if phase == "reviewed" and name in REPLACED:
                calls.append("bhms_invoke")
                retry = await bridge.call("bhms_invoke", {**request, "operation_key": f"{kind}-initial-{name}"})
                if kind == "node":  # the new namespace changes the requested target
                    assert retry.is_error and retry.error["bhmsCode"] == "KEY_CONFLICT", retry
                    retries[name] = "KEY_CONFLICT"
                else:
                    assert not retry.is_error and retry.data["operation"]["operationId"] == original[name], retry
                    retries[name] = "original operation"
                assert count(name) == before
            first = (await call("bhms_invoke", **request))["operation"]
            again = (await call("bhms_invoke", **request))["operation"]
            assert first["state"] == again["state"] == "completed"
            assert first["operationId"] == again["operationId"] and count(name) == before + 1
            if phase == "initial":
                original[name] = first["operationId"]
            nonce = secrets.token_hex(16)
            result = await call("bhms_read", device_id=device, property="illuminance", fresh=True, challenge=nonce)
            obs = result["observation"]
            assert obs["quality"] == "valid" and obs["unit"] == "lx"
            assert obs["evidence"] == "simulated" and obs["challenge"] == nonce
            readings[name] = obs["value"]
        assert set(readings) == set(CHANNELS) - set(blocked)
        assert not (await client.leases_list()).leases
    finally:
        await bridge.aclose()
    span = readings["blank"] - readings["dark"]
    assert span > 0
    ratios = {n: (readings[n] - readings["dark"]) / span for n in REPLACED if n in readings}
    assert ratios == ({} if blocked else {"sample": 0.625, "control": 0.25})
    return {"online": visible, "blocked": blocked, "priorKeyRetries": retries, "toolCalls": dict(Counter(calls)),
            "lux": readings, "transmission": ratios, "exposures": len(readings)}


@asynccontextmanager
async def photometers(*, operator_token=None):
    with tempfile.TemporaryDirectory(prefix="bhms-identity-", dir="/tmp") as directory:
        root = Path(directory)
        pki = generate_test_mtls_pki(root / "pki")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(pki["server_cert"], pki["server_key"])
        pin, token = pki["server_spki"], secrets.token_hex(24)
        principals = {"bridge": {"tokens": [token_digest(token)], "gateway": True, "scopes": ["admin"]}}
        if operator_token:
            operator = token_digest(operator_token)
            principals["operator"] = {"tokens": [operator], "scopes": ["stop:meter"]}
            (root / "operator-digest").write_text(operator)
            (root / "stops").touch()
        policy = Policy(principals, trust_same_uid=False)
        (root / "ca.pem").write_bytes(Path(pki["ca_cert"]).read_bytes())
        (root / "secret").write_text(token)
        (root / "gateway.toml").write_text(f"""[gateway]
listen = ["stdio"]
state_dir = "python"
[discovery]
registry = "endpoints.json"
ca_file = "{pki['ca_cert']}"
usb_serial_dir = "empty"
[[discovery.credentials]]
spki = "{pin}"
token_file = "secret"
""")
        servers, endpoints, counts = {}, [], Counter()
        log = root / "exposures"
        log.touch()
        async with AsyncExitStack() as stack, node_meters(root, pki) as (node, urls):
            def count(name):
                return log.read_text().splitlines().count(name) if name in urls else counts[name]

            implementations = {name: "node" if name in urls else "python" for name in CHANNELS}
            for name in CHANNELS:
                if name in urls:
                    url = urls[name]
                else:
                    server = servers[name] = meter(root, name, policy, counts, with_stop=bool(operator_token))
                    stack.push_async_callback(server.close)
                    listener = await server.listen("wss://127.0.0.1:0", ssl=tls)
                    url = f"wss://127.0.0.1:{listener.address[1]}"
                endpoints.append({"id": name, "spkiFingerprint": pin, "url": url})
            (root / "endpoints.json").write_text(json.dumps({"servers": endpoints}))
            yield root, pin, servers, node, count, implementations


async def main(path):
    report = {"fixture": "simulated photometry", "transport": "pinned WSS", "python": {}, "node": {}}
    original = {"python": {}, "node": {}}
    async with photometers() as (root, pin, servers, node, count, implementations):
        report["servers"] = implementations
        for phase in ("initial", "interrupted", "reviewed"):
            if phase == "interrupted":
                node.stdin.write(b"swap\n")
                await node.stdin.drain()
                assert await asyncio.wait_for(node.stdout.readline(), 5) == b"replaced\n"
                servers["control"].events.append("device.replaced", device_id="meter")
                assert servers["control"].store.prune_events(2**63 - 1) > 0
            for kind in ("python", "node"):
                async with controller(kind, root, phase, pin) as client:
                    report[kind][phase] = await trial(client, kind, phase, count, original[kind])
                print(kind, phase, {name: count(name) for name in CHANNELS}, flush=True)
        totals = {name: count(name) for name in CHANNELS}
        assert totals == {"dark": 6, "blank": 6, "sample": 4, "control": 4}
        report["instrumentExposureCounters"] = totals
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    asyncio.run(main(parser.parse_args().report))
