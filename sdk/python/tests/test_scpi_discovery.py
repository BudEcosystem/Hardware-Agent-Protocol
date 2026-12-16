"""Real loopback and PTY links through operator discovery, approval, execution and recovery."""

import asyncio
import json
import os
from contextlib import asynccontextmanager

import pytest

from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import ConfigError, Gateway, load_config
from bhms.protocol.errors import BhmsError
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.testing.memory import connect_in_process

PREFIX = DISCOVERY_EXT_ID + "/candidates/"
CID = "scpi-bench"
DEVICE = "lab/meter"
IDN = "SIM,Multi 1,123,1.0"
VOLTS = {"unit": "V", "minimum": -1, "maximum": 1}
PROFILE = {
    "manufacturer": "SIM", "model": "Multi 1", "device_id": "meter", "name": "Meter",
    "description": "Simulated instrument", "capabilities": ["lab.meter"],
    "properties": [
        {"name": "reading", "query": "MEAS?", "description": "Voltage", "value": VOLTS, "passive": True},
        {"name": "ready", "query": "READY?", "description": "Stable", "value": "boolean", "passive": True},
        {"name": "sample", "query": "NEXT?", "description": "Take sample", "value": VOLTS},
    ],
    "actions": [
        {"name": "set_bias", "command": "BIAS", "description": "Adjust bias", "effect": "reversible",
         "value": VOLTS, "idempotency": "absolute"},
        {"name": "zero", "command": "ZERO", "description": "Reset offset", "effect": "reversible",
         "require_true": "ready"},
    ],
}


class Instrument:
    def __init__(self, tmp_path):
        self.log = []
        self.replies = {"*IDN?": IDN, "MEAS?": "+1.1E-1", "NEXT?": "0", "READY?": "1",
                        "*OPC?": "1", "SYST:ERR?": '0,"No error"'}
        self.config = tmp_path / "gateway.toml"
        self.profile = tmp_path / "profile.json"
        self.profile.write_text(json.dumps(PROFILE))
        self.link = tmp_path / "by-id" / "usb-SCPI"
        self.link.parent.mkdir()
        self.sockets = set()
        self.checking = asyncio.Event()
        self.allow_reply = asyncio.Event()
        self.allow_reply.set()

    def configure(self, endpoint):
        self.config.write_text(f"""[gateway]
state_dir = "gateway"
connect_wait_ms = 400
[discovery]
usb_serial_dir = "by-id"
scpi_profiles = ["profile.json"]
[[discovery.scpi]]
id = "bench"
timeout_ms = 300
{endpoint}
""")

    def handle(self, line):
        self.log.append(line)
        if line.startswith("BIAS "):
            self.replies["MEAS?"] = line.split()[1]
        if line == "ZERO":
            self.replies["MEAS?"] = "0"
        return self.replies.get(line)

    async def serve(self, reader, writer):
        self.sockets.add(writer)
        try:
            while line := await reader.readline():
                reply = self.handle(line.decode().strip())
                if line.strip() == b"READY?":
                    self.checking.set()
                    await self.allow_reply.wait()
                if reply == "CLOSE":
                    break
                if reply is not None:
                    writer.write((reply + "\r\n").encode())
                    await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
            self.sockets.discard(writer)

    @asynccontextmanager
    async def gateway(self):
        async with Gateway(load_config(self.config)) as gw:
            async with await Client.from_transport(await connect_in_process(gw.rpc), timeout=10) as client:
                yield gw, client


@pytest.fixture
async def meter(tmp_path, monkeypatch):
    monkeypatch.delenv("BHMS_GATEWAY_STATE_DIR", raising=False)
    meter = Instrument(tmp_path)
    async with await asyncio.start_server(meter.serve, "127.0.0.1", 0) as server:
        meter.configure(f'host = "127.0.0.1"\nport = {server.sockets[0].getsockname()[1]}')
        yield meter
        for writer in meter.sockets:
            writer.close()


async def inspect(client):
    return await client.request(PREFIX + "inspect", {"candidateId": CID})


async def challenge(client, tier="commissioned-bounded", remember=True):
    report = await inspect(client)
    pin = report["candidate"]["scpi"]["bindingFingerprint"]
    params = {"candidateId": CID, "upstreamName": "lab", "expectedFingerprint": pin,
              "trustTier": tier, "remember": remember}
    form = await client.request(PREFIX + "commission", params)
    response = {"requestState": form["elicitation"]["requestState"], "action": "accept",
                "data": {"approved": True, "confirm_fingerprint": pin}}
    return {**params, "_meta": {ELICITATION_META_KEY: response}}


async def mount(client, **kw):
    result = await client.request(PREFIX + "commission", await challenge(client, **kw))
    assert result["commissioned"]


async def invoke(client, lease, key="zero", name="zero", **args):
    result = await client.actions_invoke(DEVICE, name, args, lease_id=lease.lease_id,
                                         operation_key=key, wait_ms=2500)
    return result.operation


async def test_scpi_loopback_commission_read_control_replay_and_restore(meter):
    async with meter.gateway() as (gw, client):
        candidate, = (await client.request(PREFIX + "scan", {}))["candidates"]
        assert candidate["candidateId"] == CID and "spkiFingerprint" not in candidate
        assert not gw.catalog and not meter.log
        params = await challenge(client)
        assert meter.log == ["*IDN?"] and not gw.catalog
        await client.request(PREFIX + "commission", params)
        desc = (await client.devices_describe(DEVICE)).description
        assert desc.identity.serial_number == "123" and desc.actions["set_bias"].requires_lease
        assert (await client.properties_read(DEVICE, "reading", fresh=True)).observation.value == 0.11
        with pytest.raises(BhmsError):
            await client.actions_invoke(DEVICE, "zero", {})
        lease = (await client.leases_acquire([DEVICE], 30000)).lease
        with pytest.raises(BhmsError):
            await invoke(client, lease, "bad", "set_bias", value=2)
        meter.replies["READY?"] = "0"
        op = await invoke(client, lease, "unstable")
        assert op.state == "failed" and op.error.may_have_acted is False
        assert "ZERO" not in meter.log and not any(s.startswith("BIAS") for s in meter.log)
        meter.replies["READY?"] = "1"
        op = await invoke(client, lease)
        assert op.state == "completed" and op.effect != "verified"
        assert (await invoke(client, lease)).operation_id == op.operation_id
        assert meter.log.count("ZERO") == 1
        assert (await invoke(client, lease, "numeric", "set_bias", value=0.45)).state == "completed"
        assert (await client.properties_read(DEVICE, "reading", fresh=True)).observation.value == 0.45
        assert meter.log.count("BIAS 0.45") == 1
        assert not gw.store.meta_get(f"discovery:spki:{CID}")
        assert "MEAS?" not in str(gw.store.meta_prefix("discovery:"))
    async with meter.gateway() as (_, client):
        assert (await client.properties_read(DEVICE, "reading", fresh=True)).observation.value == 0.45
        assert (await client.operations_get(op.operation_id)).operation.state == "completed"
        assert meter.log.count("ZERO") == 1


async def test_unknown_instrument_and_untrusted_endpoints(meter):
    meter.replies["*IDN?"] = "SIM,Unknown,123,1"
    async with meter.gateway() as (gw, client):
        report = await inspect(client)
        assert report["devices"] == [] and not report["profileMatched"]
        for params in ({}, {"url": "tcp://127.0.0.1:1"}, {"profile": PROFILE}):
            with pytest.raises(BhmsError):
                await client.request(PREFIX + "commission", {"candidateId": CID, **params})
        assert meter.log == ["*IDN?"] and not gw.catalog


@pytest.mark.parametrize("idn", ["X", "SIM,Multi 1,,1", IDN + "\n1", "SIM,Multi 1,123,\x001", "x" * 1025, None])
async def test_malformed_or_timed_out_identity_cannot_reuse_old_approval(meter, idn):
    async with meter.gateway() as (gw, client):
        params = await challenge(client)
        meter.replies["*IDN?"] = idn
        with pytest.raises(BhmsError, match="no valid SCPI identity"):
            await inspect(client)
        meter.replies["*IDN?"] = IDN
        with pytest.raises(BhmsError):
            await client.request(PREFIX + "commission", params)
        assert not gw.catalog and set(meter.log) == {"*IDN?"}


async def test_guest_and_changed_profile_suspended_then_removed(meter):
    async with meter.gateway() as (_, client):
        await mount(client, tier="guest-read")
        with pytest.raises(BhmsError) as exc:
            await client.actions_invoke(DEVICE, "zero", {})
        assert exc.value.bhms_code == "UNAUTHORIZED"
        with pytest.raises(BhmsError) as exc:
            await client.properties_read(DEVICE, "sample", fresh=True)
        assert exc.value.bhms_code == "UNAUTHORIZED"
        assert (await client.properties_read(DEVICE, "ready", fresh=True)).observation.value is True
        assert "ZERO" not in meter.log and "NEXT?" not in meter.log
    meter.log.clear()
    meter.profile.write_text(meter.profile.read_text().replace("BIAS", "OFFSET"))
    async with meter.gateway() as (gw, client):
        item, = (await client.request(PREFIX + "list", {}))["candidates"]
        assert item["status"] == "suspended" and not gw.catalog and not meter.log
        assert (await client.request(DISCOVERY_EXT_ID + "/upstreams/remove", {"upstreamName": "lab"}))["removed"]
        assert (await inspect(client))["profileMatched"]
        assert not gw.store.meta_prefix("discovery:mount:")


async def test_swapped_serial_number_before_dispatch_and_on_restart(meter):
    async with meter.gateway() as (_, client):
        await mount(client)
        lease = (await client.leases_acquire([DEVICE], 30000)).lease
        meter.replies["*IDN?"] = IDN.replace("123", "456")
        op = await invoke(client, lease)
        assert op.state == "failed" and op.effect == "none" and not op.error.may_have_acted
        assert set(meter.log) == {"*IDN?"}
    async with meter.gateway() as (gw, client):
        assert not gw.catalog and not (await client.devices_list()).devices
        assert set(meter.log) == {"*IDN?"}
        meter.replies["*IDN?"] = IDN
        async with asyncio.timeout(8):
            while not (await client.devices_list()).devices:
                await asyncio.sleep(0.05)
        assert (await client.properties_read(DEVICE, "reading", fresh=True)).observation.value == 0.11


@pytest.mark.parametrize("fault", [("*OPC?", "CLOSE"), ("SYST:ERR?", '-113,"Undefined header"'),
                                    ("*OPC?", None), ("SYST:ERR?", '0,"ok"\n0')])
async def test_lost_or_bad_ack_is_unknown_and_never_replayed(meter, fault):
    meter.replies[fault[0]] = fault[1]
    async with meter.gateway() as (_, client):
        await mount(client)
        lease = (await client.leases_acquire([DEVICE], 30000)).lease
        op = await invoke(client, lease)
        assert op.state == "unknown" and op.effect == "unknown" and op.error.may_have_acted
        assert (await invoke(client, lease)).operation_id == op.operation_id
        assert meter.log.count("ZERO") == 1
    async with meter.gateway() as (_, client):
        assert (await client.operations_get(op.operation_id)).operation.state == "unknown"
        assert meter.log.count("ZERO") == 1


@pytest.mark.parametrize(("query", "name", "bad"), [
    ("MEAS?", "reading", "9.9E37"), ("MEAS?", "reading", "NaN"), ("MEAS?", "reading", "0_1"),
    ("READY?", "ready", "2"), ("READY?", "ready", "False"),
])
async def test_invalid_observation_is_never_valid(meter, query, name, bad):
    async with meter.gateway() as (_, client):
        await mount(client)
        assert (await client.properties_read(DEVICE, name, fresh=True)).observation.quality == "valid"
        meter.replies[query] = bad
        result = await client.properties_read(DEVICE, name, fresh=True)
        assert result.observation.quality == "invalid"


async def test_profile_validation_before_any_connection(meter):
    original = meter.config.read_text()
    for bad in [original.replace("127.0.0.1", "localhost"), original.replace("timeout_ms", "token"),
                original.replace('["profile.json"]', '["profile.json", "profile.json"]'),
                original + '[[discovery.scpi]]\nid="two"\n' + original.split("timeout_ms = 300\n")[1]]:
        meter.config.write_text(bad)
        with pytest.raises(ConfigError):
            load_config(meter.config)
    meter.config.write_text(original)
    for src, dst in [("BIAS", "BIAS;ZERO"), ("NEXT?", "NEXT?\\nZERO"), ("MEAS?", "bad"),
                     ('"maximum": 1', '"maximum": -1'), ('"require_true": "ready"', '"require_true": "sample"')]:
        meter.profile.write_text(json.dumps(PROFILE).replace(src, dst))
        with pytest.raises(ConfigError):
            load_config(meter.config)
    assert not meter.log


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="requires PTYs")
async def test_serial_replug_and_removal(meter):
    loop = asyncio.get_running_loop()
    descriptors = []

    def attach():
        master, slave = os.openpty()
        descriptors.append((master, slave))
        meter.link.unlink(missing_ok=True)
        meter.link.symlink_to(os.ttyname(slave))
        pending = bytearray()

        def respond():
            pending.extend(os.read(master, 1024))
            while b"\n" in pending:
                stop = pending.index(b"\n") + 1
                reply = meter.handle(pending[:stop].decode().strip())
                del pending[:stop]
                if reply is not None:
                    os.write(master, (reply + "\n").encode())

        loop.add_reader(master, respond)

    try:
        attach()
        meter.configure('by_id = "usb-SCPI"\nbaud = 9600')
        async with meter.gateway() as (gw, client):
            candidate, = (await client.request(PREFIX + "scan", {}))["candidates"]
            assert candidate["candidateId"] == CID and meter.log == []
            pending = await challenge(client)
            attach()
            with pytest.raises(BhmsError, match="line changed"):
                await client.request(PREFIX + "commission", pending)
            assert not gw.catalog and meter.log == ["*IDN?"]
            await mount(client)
            lease = (await client.leases_acquire([DEVICE], 30000)).lease
            assert (await invoke(client, lease)).state == "completed"
            assert meter.log.count("ZERO") == 1
        attach()
        async with meter.gateway() as (gw, client):
            assert (await client.properties_read(DEVICE, "reading", fresh=True)).observation.value == 0
            assert (await client.request(DISCOVERY_EXT_ID + "/upstreams/remove", {"upstreamName": "lab"}))["removed"]
            assert not gw.catalog and (await inspect(client))["profileMatched"]
    finally:
        for master, slave in descriptors:
            loop.remove_reader(master)
            os.close(master)
            os.close(slave)


async def test_scoped_agent_cannot_consume_samples_or_supply_endpoints(meter):
    from bhms.bridges import AgentBridge
    from bhms.runtime.authority import token_digest

    meter.config.write_text(meter.config.read_text() + f'''[principals.reader]
tokens = ["{token_digest("observer-test")}"]
scopes = ["read", "lease"]
''')
    async with meter.gateway() as (gw, operator):
        listener = await gw.listen("ws://127.0.0.1:0")
        async with await Client.connect(f"ws://127.0.0.1:{listener.address[1]}", token="observer-test") as agent:
            with pytest.raises(BhmsError) as err:
                await agent.request(PREFIX + "inspect", {"candidateId": CID, "host": "127.0.0.1"})
            assert err.value.bhms_code == "INVALID_ARGUMENT"
            with pytest.raises(BhmsError) as err:
                await agent.request(PREFIX + "commission", {"candidateId": CID})
            assert err.value.bhms_code == "UNAUTHORIZED" and not meter.log
            await mount(operator)
            bridge = AgentBridge(agent, discovery_tool=True)
            try:
                result = await bridge.call("bhms_candidates", {})
                assert result.data["candidates"][0]["hasScpiProfile"]
                assert all(s not in str(result.data) for s in ("127.0.0.1", IDN, "local-scpi:", "MEAS?"))
            finally:
                await bridge.aclose()
            lease = (await agent.leases_acquire([DEVICE], 10000)).lease
            with pytest.raises(BhmsError) as err:
                await agent.properties_read(DEVICE, "sample", fresh=True, lease_id=lease.lease_id)
            assert err.value.bhms_code == "UNAUTHORIZED" and "NEXT?" not in meter.log


async def test_cli_rechecks_identity_across_gateway_processes(meter, monkeypatch):
    import sys

    monkeypatch.delenv("BHMS_URL", raising=False)
    monkeypatch.delenv("BHMS_TOKEN", raising=False)

    async def run(command, *args, expected=0):
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "bhms", command, str(meter.config), *args,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        output, error = await asyncio.wait_for(process.communicate(b"y\n"), 25)
        assert process.returncode == expected, error
        return json.loads(output) if expected == 0 else error.decode()

    report = await run("discover", "--inspect", CID)
    fp = report["candidate"]["scpi"]["bindingFingerprint"]
    params = (CID, "--as", "lab", "--remember", "--fingerprint", fp)
    meter.replies["*IDN?"] = IDN.replace("123", "456")
    assert "fingerprint mismatch" in await run("commission", *params, expected=1)
    meter.replies["*IDN?"] = IDN
    assert (await run("commission", *params))["commissioned"]
    assert (await run("ls", "--json"))[0]["deviceId"] == DEVICE
    assert (await run("unmount", "lab"))["removed"]
    assert set(meter.log) == {"*IDN?"}


@pytest.mark.parametrize("mutual", [True, False])
async def test_tls_pin_checked_before_identification_and_before_restore(meter, tmp_path, mutual):
    import ssl

    pytest.importorskip("cryptography")
    from bhms.runtime.auth_enterprise import build_mtls_server_context, generate_test_mtls_pki

    keys = generate_test_mtls_pki(tmp_path / "certs")
    if mutual:
        tls = build_mtls_server_context(keys["server_cert"], keys["server_key"], keys["ca_cert"])
    else:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(keys["server_cert"], keys["server_key"])

    async with await asyncio.start_server(meter.serve, "127.0.0.1", 0, ssl=tls) as server:
        port = server.sockets[0].getsockname()[1]

        def configure(pin):
            options = f'ca_file = "{keys["ca_cert"]}"\nspki = "{pin}"'
            if mutual:
                options += f'\nclient_cert = "{keys["client_cert"]}"\nclient_key = "{keys["client_key"]}"'
            meter.configure(f'host = "127.0.0.1"\nport = {port}\n[discovery.scpi.tls]\n{options}')

        configure(keys["client_spki"])
        async with meter.gateway() as (_, client):
            with pytest.raises(BhmsError, match="no valid SCPI identity"):
                await inspect(client)
            assert not meter.log
        configure(keys["server_spki"])
        async with meter.gateway() as (gw, client):
            await mount(client)
            item, = (await client.request(PREFIX + "list", {}))["candidates"]
            assert item["authMode"] == ("scpi-mtls" if mutual else "scpi-tls")
            assert (await client.properties_read(DEVICE, "ready", fresh=True)).observation.value
            assert str(keys["client_key"]) not in str(gw.store.meta_prefix("discovery:"))
        async with meter.gateway() as (_, client):
            assert (await client.properties_read(DEVICE, "ready", fresh=True)).observation.value
        meter.log.clear()
        configure(keys["client_spki"])
        async with meter.gateway() as (gw, client):
            item, = (await client.request(PREFIX + "list", {}))["candidates"]
            assert item["status"] == "suspended" and not meter.log and not gw.catalog


async def test_stop_while_guard_pending_withholds_command(meter):
    async with meter.gateway() as (_, client):
        await mount(client)
        lease = (await client.leases_acquire([DEVICE], 30000)).lease
        meter.allow_reply.clear()
        op = (await client.actions_invoke(DEVICE, "zero", {}, lease_id=lease.lease_id,
                                          operation_key="interrupted")).operation
        try:
            await asyncio.wait_for(meter.checking.wait(), 2)
            await client.stop("stop while checking", device_ids=[DEVICE], wait_ms=30)
        finally:
            meter.allow_reply.set()
        final = (await client.operations_wait(op.operation_id, 2000)).operation
        assert "ZERO" not in meter.log
        assert final.state in ("failed", "canceled") and final.effect == "none"


@pytest.mark.parametrize(("identity", "reason"), [
    (None, "timed out"), ("broken-peer-reply", "malformed"), ("SIM,Multi 1,456,1.0", "changed"),
])
async def test_restore_reports_distinct_identity_failures_without_peer_text(meter, identity, reason):
    async with meter.gateway() as (_, client):
        await mount(client)
    meter.replies["*IDN?"] = identity
    async with meter.gateway() as (gateway, _):
        assert DEVICE not in gateway.catalog
        assert gateway.upstreams["lab"].cause == f"OSError: SCPI identity {reason}"
    assert set(meter.log) == {"*IDN?"}


async def test_gateway_does_not_count_local_scpi_acquisition_twice(meter):
    async with meter.gateway() as (_, client):
        await mount(client)
        meter.allow_reply.clear()
        loop = asyncio.get_running_loop()
        start = loop.time()
        read = asyncio.create_task(client.properties_read(DEVICE, "ready", challenge="once"))
        try:
            await asyncio.wait_for(meter.checking.wait(), 2)
            await asyncio.sleep(.110)
        finally:
            meter.allow_reply.set()
        sample = (await read).observation
        elapsed_ms = (loop.time() - start) * 1000
        assert sample.value is True and sample.challenge == "once"
        # The gateway and this commissioned driver share a monotonic clock.
        assert 100 <= sample.age_ms <= elapsed_ms + 3
        assert meter.log.count("READY?") == 1


@pytest.mark.parametrize("change", ["startup", "different-epoch", "replaced", "gap"])
async def test_late_epoch_during_scpi_acquisition(meter, change):
    """A restored adapter can replay its own startup event after admitting the first read."""
    async with meter.gateway() as (gw, client):
        await mount(client)
        up = gw.upstreams["lab"]
        epoch = up.cfg.connector.server.observations.epoch
        meter.allow_reply.clear()
        read = asyncio.create_task(client.properties_read(DEVICE, "ready", fresh=True))
        try:
            await asyncio.wait_for(meter.checking.wait(), 2)
            if change == "gap":
                up.hooks.events_gap(up)
            else:
                kind = "device.replaced" if change == "replaced" else "device.epoch"
                gw._ingest(up, {"type": kind, "deviceId": "meter",
                                "data": {"epoch": "other" if change == "different-epoch" else epoch}})
        finally:
            meter.allow_reply.set()
        if change == "startup":
            assert (await read).observation.value is True
        else:
            with pytest.raises(BhmsError) as exc:
                await read
            assert exc.value.bhms_code == "DEVICE_UNAVAILABLE"
        assert meter.log.count("READY?") == 1
