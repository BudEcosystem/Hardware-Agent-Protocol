"""Assigned Modbus TCP equipment on loopback, without SimLab or an optional transport package."""
import asyncio
import struct
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest

from bhms import DeviceServer
from bhms.drivers.modbus_tcp import ModbusProfile, Register, attach_modbus_tcp
from bhms.protocol.errors import BhmsError
from bhms.testing import connect

DELAY = Register("delay", 3, "holding", "ms", "delay", scale=.1, minimum=0, maximum=99, writable=True)
FEEDBACK = Register("feedback", 1, "input", "ms", "optical observation", scale=.01, signed=True,
                    invalid_raw=32767, evidence="measured")
PROFILE = ModbusProfile("timer", "Pulse timer", "Exposure delay", ("lab.timer",), (DELAY, FEEDBACK), slave=11)


@pytest.mark.parametrize("change", [
    dict(address=65536), dict(address=-1), dict(address=True), dict(scale=0), dict(scale=float("nan")),
    dict(minimum=.1 + .2), dict(maximum=.3 - .2), dict(scale=10**400),
    dict(scale=-1), dict(minimum=None), dict(maximum=None), dict(minimum=-.1), dict(maximum=6553.6),
    dict(maximum=6553.55), dict(maximum=3276.8, signed=True), dict(offset=-1), dict(offset=.25),
    dict(table="input"), dict(evidence="measured"), dict(invalid_raw=10), dict(unit=None), dict(boolean=True),
])
def test_invalid_profiles_are_rejected_before_opening_a_socket(change):
    with pytest.raises(ValueError):
        replace(DELAY, **change)


def test_unicast_only_and_distinct_registers():
    for options in (dict(slave=0), dict(slave=248), dict(registers=()), dict(tag_register=3),
                    dict(registers=(DELAY, replace(DELAY, address=2))),
                    dict(registers=(DELAY, replace(DELAY, name="other")))):
        with pytest.raises(ValueError):
            replace(PROFILE, **options)


def test_exact_signed_scaling_offset_sentinels_and_boolean_readings():
    fine = replace(FEEDBACK, scale=1e-8, offset=2)
    for raw, expected in [(0, -2e-8), (65535, -3e-8), (32768, -.00032770)]:
        assert fine.decode(raw) == expected and fine.encode(expected) == raw
    for invalid in (32767, -1, 65536, True):
        with pytest.raises(ValueError):
            fine.decode(invalid)
    assert DELAY.encode(.1 + .2) == 3
    for invalid in (True, 0.11, -1, 99.1, 10**400, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            DELAY.encode(invalid)
    bit = Register("enabled", 2, "holding", None, "integration enabled", boolean=True, writable=True)
    assert bit.decode(0) is False and bit.decode(1) is True
    with pytest.raises(ValueError):
        bit.decode(2)


class Timer:
    def __init__(self):
        self.connections = 0
        self.calls = []
        self.raw = 10
        self.measured = 65535
        self.fault = ""
        self.entered, self.resume = asyncio.Event(), asyncio.Event()

    async def serve(self, reader, writer):
        self.connections += 1
        try:
            while True:
                tid, protocol, size, unit, code, address, word = struct.unpack(">HHHBBHH", await reader.readexactly(12))
                assert (protocol, size, unit) == (0, 6, 11)
                self.calls.append((code, address, word))
                f = self.fault
                if code == 6:
                    if f == "disconnect":
                        return
                    if f == "illegal":
                        body = b"\x86\x02"
                    elif f == "failure":
                        body = b"\x86\x04"
                    else:
                        self.raw = word + (f == "adjacent")
                        body = struct.pack(">BHH", 6, address + (f == "address"), word + (f == "value"))
                        if f == "lost":
                            return
                else:
                    if f == "stall":
                        self.entered.set()
                        await self.resume.wait()
                    assert code in (3, 4) and word == 1
                    if code == 3 and f == "read-refused":
                        body = b"\x83\x02"
                    else:
                        body = struct.pack(">BBH", code ^ (f == "function"), 2 + (f == "count"),
                                           self.raw if code == 3 else self.measured)
                header = struct.pack(">HHHB", tid + (f == "transaction"), int(f == "protocol"),
                                     len(body) + 1 + (f == "length"), unit + (f == "unit"))
                writer.write(header[:4])
                await writer.drain()
                await asyncio.sleep(0)
                writer.write(header[4:] + body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()


@pytest.fixture
async def timer():
    peer = Timer()
    async with await asyncio.start_server(peer.serve, "127.0.0.1", 0) as tcp:
        peer.port = tcp.sockets[0].getsockname()[1]
        yield peer
        peer.resume.set()


@asynccontextmanager
async def rig(peer, directory=None, profile=PROFILE, **options):
    server = DeviceServer("unit", state_dir=directory) if directory else DeviceServer("unit", store=None)
    link = attach_modbus_tcp(server, profile, "127.0.0.1", peer.port, **options)
    try:
        async with connect(server) as client:
            yield server, client
    finally:
        await link.close()


async def write(client, value=2.4, **kwargs):
    result = await client.actions_invoke("timer", "set_delay", {"value": value}, wait_ms=2500, **kwargs)
    return result.operation


async def test_modbus_grant_discovery_validation_and_replay(timer):
    async with rig(timer) as (_, client):
        desc = (await client.devices_describe("timer")).description
        spec = desc.actions["set_delay"]
        assert spec.requires_lease and spec.input["properties"]["value"]["multipleOf"] == .1
        assert spec.completion_evidence == "reported"
        with pytest.raises(BhmsError, match="lease") as denied:
            await write(client)
        assert denied.value.bhms_code == "LEASE_REQUIRED"
        lease = (await client.leases_acquire(["timer/registers"], 30000)).lease
        before = timer.calls.copy()
        for value, error in ((-.1, "OUT_OF_RANGE"), (100, "OUT_OF_RANGE"), (.24, "INVALID_ARGUMENT")):
            with pytest.raises(BhmsError) as exc:
                await write(client, value, lease_id=lease.lease_id)
            assert exc.value.bhms_code == error and not exc.value.may_have_acted
        with pytest.raises(BhmsError) as exc:
            await write(client, lease_id=lease.lease_id, require={"effect": "verified"})
        assert exc.value.bhms_code == "UNSUPPORTED"
        assert timer.calls == before and not (await client.operations_list()).operations
        op = await write(client, operation_key="delay-1", lease_id=lease.lease_id)
        await client.leases_release(lease.lease_id)
        assert (op.state, op.effect, op.result) == ("completed", "unverified", {"value": 2.4})
        assert (await write(client, operation_key="delay-1")).operation_id == op.operation_id
        assert timer.calls[len(before):] == [(6, 3, 24), (3, 3, 1)]
        assert (await client.properties_read("timer", "feedback", fresh=True)).observation.value == -.01
        timer.measured = 32767
        obs = (await client.properties_read("timer", "feedback", fresh=True)).observation
        assert obs.quality == "invalid" and obs.value is None


@pytest.mark.parametrize("fault", ["transaction", "protocol", "length", "unit", "function", "count", "value",
                                   "address", "disconnect", "lost", "failure", "read-refused", "illegal", "adjacent"])
async def test_wire_disagreement_never_proves_completion(timer, fault):
    async with rig(timer, requires_lease=False) as (server, client):
        timer.fault = fault
        op = await write(client, operation_key="attempt")
        if fault in ("illegal", "adjacent"):
            assert op.state == "failed" and op.error.may_have_acted == (fault == "adjacent")
        else:
            assert op.state == "unknown" and op.error.may_have_acted
            assert not await server.reconcile()
            with pytest.raises(BhmsError) as exc:
                await write(client)
            assert exc.value.bhms_code == "STALE"
        assert (await write(client, operation_key="attempt")).operation_id == op.operation_id
        assert [c for c in timer.calls if c[0] == 6] == [(6, 3, 24)]


@pytest.mark.parametrize("change", ["same", "address", "offset", "unpinned", "adjacent"])
async def test_durable_reconciliation_needs_the_reviewed_binding_and_exact_word(tmp_path, timer, change):
    async with rig(timer, tmp_path, requires_lease=False, reconcile_setpoints=True) as (_, client):
        pin = (await client.devices_describe("timer")).description.digest
        timer.fault = "lost"
        op = await write(client, {"unit": "ms", "value": 2.4},
                         description_digest=pin if change != "unpinned" else None)
        assert op.state == "unknown" and timer.raw == 24
    timer.fault = ""
    if change == "adjacent":
        timer.raw += 1
    reg = replace(DELAY, address=7) if change == "address" else DELAY
    if change == "offset":
        reg = replace(DELAY, offset=1)
        timer.raw += 1
    async with rig(timer, tmp_path, replace(PROFILE, registers=(reg, FEEDBACK)),
                   requires_lease=False, reconcile_setpoints=True) as (_, client):
        after = (await client.operations_get(op.operation_id)).operation
        if change == "same":
            assert (after.state, after.effect, after.result) == ("completed", "unverified", {"value": 2.4})
        else:
            assert after.state == "unknown"
        assert [c for c in timer.calls if c[0] == 6] == [(6, 3, 24)]


async def test_lease_release_while_waiting_for_the_connection_blocks_write(timer):
    async with rig(timer) as (_, client):
        lease = (await client.leases_acquire(["timer/registers"], 30000)).lease
        timer.fault = "stall"
        pending = asyncio.create_task(client.properties_read("timer", "feedback", fresh=True))
        await asyncio.wait_for(timer.entered.wait(), 1)
        setpoint = asyncio.create_task(write(client, lease_id=lease.lease_id))
        async with asyncio.timeout(2):
            while not (await client.operations_list()).operations:
                await asyncio.sleep(.01)
        await client.leases_release(lease.lease_id)
        timer.resume.set()
        await pending
        op = await setpoint
        assert op.state in ("failed", "canceled") and op.effect == "none"
        assert not [c for c in timer.calls if c[0] == 6]


def gateway_file(folder, port, *, extra="", profile_tail=""):
    (folder / "timer.toml").write_text("""device_id = "timer"
name = "Simulated optical timer"
description = "Local test timer"
capabilities = ["lab.timer"]

[[registers]]
name = "delay"
description = "Delay before exposure"
address = 3
table = "holding"
unit = "ms"
scale = 0.1
minimum = 0
maximum = 99
writable = true

[[registers]]
name = "feedback"
description = "Timing sensor"
address = 1
table = "input"
unit = "ms"
scale = 0.01
signed = true
invalid_raw = 32767
evidence = "measured"
""" + profile_tail)
    path = folder / "gateway.toml"
    path.write_text(f"""[gateway]
id = "optics"

[[upstream]]
name = "rack"
type = "modbus-tcp"
host = "127.0.0.1"
unit_id = 11
port = {port}
profile = "timer.toml"
""" + extra)
    return path


@pytest.mark.parametrize("error", ["bad-profile", "wrong-unit", "bad-port", "multicast", "duplicate",
                                  "another-transport", "no-endpoint", "unknown", "bad-timing", "missing-profile"])
async def test_gateway_validates_modbus_assignments_offline(timer, tmp_path, error):
    from bhms.gateway.config import ConfigError, load_config

    path = gateway_file(tmp_path, timer.port, profile_tail='unrecognised = "yes"\n' if error == "bad-profile" else "")
    text = path.read_text()
    if error == "duplicate":
        text += "[[upstream]]" + text.split("[[upstream]]")[1].replace('"rack"', '"other"')
    changes = {
        "wrong-unit": ("unit_id = 11", "unit_id = 0"),
        "bad-port": (f"port = {timer.port}", "port = false"),
        "multicast": ("127.0.0.1", "224.0.0.251"),
        "another-transport": ("[[upstream]]", '[[upstream]]\nstdio = "unused"'),
        "no-endpoint": ('host = "127.0.0.1"', ""),
        "unknown": ("profile =", "proflie ="),
        "bad-timing": ("[[upstream]]", "[[upstream]]\nreply_timeout_ms = 0"),
        "missing-profile": ("timer.toml", "missing.toml"),
    }
    if error in changes:
        text = text.replace(*changes[error])
    path.write_text(text)
    with pytest.raises(ConfigError, match="Modbus"):
        load_config(path)
    assert not timer.connections and not (tmp_path / "state").exists()


async def test_gateway_config_discovery_restart_and_durable_replay(timer, tmp_path):
    from bhms.client import Client
    from bhms.gateway import Gateway
    from bhms.gateway.config import load_config

    path = gateway_file(tmp_path, timer.port)
    for replay in (False, True):
        cfg = load_config(path)
        if not replay:
            assert not timer.connections
        async with Gateway(cfg) as gw:
            endpoint = f"unix:{tmp_path}/gateway.sock"
            await gw.listen(endpoint)
            async with await Client.connect(endpoint, strict=True) as client:
                items = [d async for d in client.iter_devices()]
                assert [d.device_id for d in items] == ["rack/timer"]
                desc = (await client.devices_describe("rack/timer")).description
                action = desc.actions["set_delay"]
                assert action.requires_lease and action.resources == ["rack/timer/registers"]
                lease = (await client.leases_acquire(action.resources, 15000)).lease
                res = await client.actions_invoke("rack/timer", "set_delay", {"value": 1.5}, lease_id=lease.lease_id,
                                                  description_digest=desc.digest, operation_key="run-one", wait_ms=3000)
                assert bool(res.replayed) is replay
                assert res.operation.state == "completed" and res.operation.effect == "unverified"
                assert res.operation.result == {"value": 1.5}
                await client.leases_release(lease.lease_id)
    assert [c for c in timer.calls if c[0] == 6] == [(6, 3, 15)]


async def test_gateway_rediscovers_an_assigned_read_only_unit_when_the_link_returns(timer, tmp_path):
    from bhms.client import Client
    from bhms.gateway import Gateway
    from bhms.gateway.config import load_config

    path = gateway_file(tmp_path, timer.port, extra="read_only = true\nhealth_interval_ms = 100\n")
    async with Gateway(load_config(path)) as gw:
        endpoint = f"unix:{tmp_path}/control.sock"
        await gw.listen(endpoint)
        async with await Client.connect(endpoint, strict=True) as client:
            async def reaches(status):
                async with asyncio.timeout(6):
                    while (await client.devices_list()).devices[0].status != status:
                        await asyncio.sleep(.04)

            await reaches("online")
            before = timer.connections
            timer.fault = "transaction"
            await reaches("offline")
            timer.measured = 125
            timer.fault = ""
            await reaches("online")
            assert timer.connections > before
            obs = (await client.properties_read("rack/timer", "feedback", fresh=True)).observation
            assert obs.value == 1.25 and obs.quality == "valid"
            with pytest.raises(BhmsError) as exc:
                await client.leases_acquire(["rack/timer/registers"], 3000)
            assert exc.value.bhms_code == "UNAUTHORIZED"
            assert not [c for c in timer.calls if c[0] == 6]


@pytest.mark.parametrize("fresh_config", [False, True])
async def test_gateway_reopens_and_acquires_a_new_reading_after_restart(timer, tmp_path, fresh_config):
    from bhms.client import Client
    from bhms.gateway import Gateway
    from bhms.gateway.config import load_config

    path = gateway_file(tmp_path, timer.port, extra="read_only = true\n")
    cfg = load_config(path)
    endpoint = f"unix:{tmp_path}/control.sock"
    for expected in (100, 200):
        timer.measured = expected
        async with Gateway(load_config(path) if fresh_config else cfg) as gw:
            await gw.listen(endpoint)
            async with await Client.connect(endpoint, strict=True) as client:
                obs = (await client.properties_read("rack/timer", "feedback", fresh=True)).observation
                assert obs.quality == "valid" and obs.value == expected / 100
    assert timer.connections == 2
