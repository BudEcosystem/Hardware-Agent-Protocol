"""GATT profile and lifecycle tests. The optional BLE runs only use virtual HCI controllers."""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID, DiscoveryExtension
from bhms.gateway import ConfigError, Gateway, GatewayConfig
from bhms.gateway.ble import BleBinding, Scalar
from bhms.gateway.config import DiscoveryConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.testing.memory import connect_in_process

PROFILE = Path(__file__).resolve().parents[3] / "examples/bhms/ble/optical-tile.json"
CENTRAL = "F0:00:00:00:00:01"
SCAN = DISCOVERY_EXT_ID + "/candidates/scan"
LIST = DISCOVERY_EXT_ID + "/candidates/list"
INSPECT = DISCOVERY_EXT_ID + "/candidates/inspect"
COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"
REMOVE = DISCOVERY_EXT_ID + "/upstreams/remove"
UID = "optics/tile"


@pytest.fixture
def settings(tmp_path):
    data = dict(hci="usb:0", address=CENTRAL, bonds="bonds", profiles=[str(PROFILE)], scan_ms=250, timeout_ms=800)
    return DiscoveryConfig.from_dict({"ble": data}, tmp_path).ble


@pytest.fixture
async def fixture(settings):
    pytest.importorskip("bumble")
    from bhms.testing.ble import rack
    async with rack(settings) as (radio, tiles):
        yield radio, tiles[0]


@asynccontextmanager
async def gateway(tmp_path, radio, *, principals=None):
    ext = DiscoveryExtension(ble=radio, usb_serial_dir=tmp_path / "empty")
    gw = Gateway(GatewayConfig(state_dir=tmp_path / "state", connect_wait_ms=3500, principals=principals or {}))
    ext.attach(gw)
    async with gw, await Client.from_transport(await connect_in_process(gw.rpc), strict=True) as client:
        yield gw, client


async def until(check, seconds=8):
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(.03)


async def scan(client):
    row, = (await client.request(SCAN, {}))["candidates"]
    assert row["source"] == "ble" and row["status"] == "quarantined"
    return row


async def prompt(client, row, tier="commissioned-bounded"):
    pin = row["ble"]["bindingFingerprint"]
    args = {"candidateId": row["candidateId"], "upstreamName": "optics", "remember": True,
            "expectedFingerprint": pin, "trustTier": tier}
    form = (await client.request(COMMISSION, args))["elicitation"]
    assert row["ble"]["address"] in form["prompt"] and row["ble"]["profileDigest"] in form["prompt"]
    return {**args, "_meta": {ELICITATION_META_KEY: {"requestState": form["requestState"], "action": "accept",
                                                       "data": {"approved": True, "confirm_fingerprint": pin}}}}


async def mount(client, tier="commissioned-bounded"):
    row = await scan(client)
    assert (await client.request(COMMISSION, await prompt(client, row, tier)))["commissioned"]
    return row


async def submit(client, value, key, lease):
    res = await client.actions_invoke(UID, "set_level", {"value": value}, operation_key=key,
                                      lease_id=lease.lease_id, wait_ms=3000)
    return res.operation


async def test_numeric_bond_admission_read_write_restart_and_replay(fixture, settings, tmp_path):
    radio, tile = fixture
    async with gateway(tmp_path, radio) as (gw, client):
        row = await scan(client)
        assert not row["ble"]["paired"] and not tile.host.connections
        params = {"candidateId": row["candidateId"]}
        assert (await client.request(INSPECT, params))["localProfile"]["service"] == row["ble"]["service"]
        with pytest.raises(BhmsError) as unpaired:
            await client.request(COMMISSION, params)
        assert unpaired.value.bhms_code == "PRECONDITION_FAILED"
        assert not gw.upstreams and not tile.host.connections
    await radio.pair(tile.address, tile.compare)
    await radio.close()
    key = settings.load_key(tile.address)
    assert key and len(key) == 16
    async with gateway(tmp_path, radio) as (gw, client):
        row = await scan(client)
        bridge = AgentBridge(client, discovery_tool=True)
        projected = (await bridge.call("bhms_candidates", {})).data
        assert projected["candidates"][0]["hasBleProfile"] is True
        assert tile.address not in json.dumps(projected) and row["ble"]["bindingFingerprint"] not in json.dumps(projected)
        assert key.hex() not in json.dumps(row) and not gw.catalog
        args = await prompt(client, row)
        with pytest.raises(BhmsError):
            await client.request(COMMISSION, {**args, "address": tile.address})
        assert not tile.host.connections
        await mount(client)
        assert key.hex() not in json.dumps(gw.store.meta_prefix("discovery:"))
        assert not tile.reads and not tile.writes
        obs = (await client.properties_read(UID, "illuminance", fresh=True, max_age_ms=500)).observation
        assert obs.value == 12 and obs.evidence == "simulated"
        with pytest.raises(BhmsError):
            await client.actions_invoke(UID, "set_level", {"value": 20}, operation_key="missing-lease")
        lease = (await client.leases_acquire([UID], 15000)).lease
        tile.ready = False
        denied = await submit(client, 20, "guard", lease)
        assert denied.error.bhms_code == "PRECONDITION_FAILED" and not denied.error.may_have_acted and not tile.writes
        tile.ready = True
        op = await submit(client, 20.5, "lamp", lease)
        assert op.state == "completed" and op.result["acknowledged"] is True
        assert tile.writes == [205]
        await client.leases_release(lease.lease_id)
    async with gateway(tmp_path, radio) as (gw, client):
        assert gw.upstreams["optics"].available
        obs = (await client.properties_read(UID, "illuminance", fresh=True, max_age_ms=500)).observation
        assert obs.value == 114.5
        assert (await submit(client, 20.5, "lamp", lease)).operation_id == op.operation_id
        assert tile.writes == [205]
        assert (await client.request(REMOVE, {"upstreamName": "optics"}))["removed"]
        assert not gw.catalog


async def test_dropped_response_stays_unknown_and_old_lease_is_fenced(fixture, tmp_path):
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    async with gateway(tmp_path, radio) as (gw, client):
        await mount(client)
        lease = (await client.leases_acquire([UID], 30000)).lease
        tile.response_gate = asyncio.Event()
        task = asyncio.create_task(submit(client, 42, "cut", lease))
        await asyncio.wait_for(tile.written.wait(), 3)
        assert tile.writes == [420]
        connection, = tile.host.connections.values()
        await connection.disconnect()
        await until(lambda: not gw.upstreams["optics"].available)
        tile.response_gate.set()
        op = await task
        assert op.state == "unknown" and op.error.may_have_acted
        await until(lambda: gw.upstreams["optics"].available)
        with pytest.raises(BhmsError):
            await client.leases_renew(lease.lease_id, 10000)
        retry = await submit(client, 42, "cut", lease)
        assert retry.operation_id == op.operation_id and retry.state == "unknown"
        assert (await client.properties_read(UID, "level", fresh=True)).observation.value == 42
        assert tile.writes == [420]
    async with gateway(tmp_path, radio) as (_, client):
        retry = await submit(client, 42, "cut", lease)
        assert retry.operation_id == op.operation_id and retry.state == "unknown" and tile.writes == [420]


async def test_bond_removed_during_review_and_after_mount(fixture, settings, tmp_path):
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    path = settings.bond_path(tile.address)
    async with gateway(tmp_path, radio) as (gw, client):
        row = await scan(client)
        args = await prompt(client, row)
        path.chmod(0o644)
        with pytest.raises(BhmsError) as denied:
            await client.request(COMMISSION, args)
        assert denied.value.bhms_code == "PRECONDITION_FAILED" and not gw.upstreams
        path.chmod(0o600)
        await mount(client)
        path.unlink()
        await until(lambda: not gw.upstreams["optics"].available)
        assert not tile.writes
    async with gateway(tmp_path, radio) as (gw, client):
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["status"] == "suspended" and not gw.upstreams and not tile.host.connections
        assert (await client.request(REMOVE, {"upstreamName": "optics"}))["removed"]
        assert not (await scan(client))["ble"]["paired"]


async def test_invalid_samples_guest_control_and_profile_drift(fixture, settings, tmp_path):
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    async with gateway(tmp_path, radio) as (gw, client):
        await mount(client, "guest-read")
        assert (await client.properties_read(UID, "illuminance", fresh=True)).observation.value == 12
        for bad in (b"\xff", b"\xff\xff"):
            tile.bad_sample = bad
            reading = (await client.properties_read(UID, "illuminance", fresh=True)).observation
            assert reading.quality == "invalid" and reading.value is None
        with pytest.raises(BhmsError) as denied:
            await client.actions_invoke(UID, "set_level", {"value": 20}, operation_key="guest")
        assert denied.value.bhms_code == "UNAUTHORIZED" and not tile.writes
    from dataclasses import replace
    changed = settings.profiles[0].model_copy(update={"name": "different profile"})
    radio.settings = replace(settings, profiles=(changed,))
    async with gateway(tmp_path, radio) as (gw, client):
        candidate, = (await client.request(LIST, {}))["candidates"]
        assert candidate["status"] == "suspended" and not gw.upstreams and not tile.host.connections


async def test_incorrect_bond_refuses_even_matching_service(fixture, settings, tmp_path):
    import secrets
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    settings.bond_path(tile.address).unlink()
    settings.save(tile.address, secrets.token_bytes(16))
    async with gateway(tmp_path, radio) as (gw, client):
        with pytest.raises(BhmsError) as denied:
            await asyncio.wait_for(mount(client), 5)
        assert denied.value.bhms_code == "DEVICE_UNAVAILABLE"
        assert not gw.upstreams and not tile.reads and not tile.writes and not gw.store.meta_prefix("discovery:mount:")


async def test_operator_declines_numeric_comparison(fixture, settings):
    radio, tile = fixture
    calls = []

    async def refuse(number, digits):
        calls.append(digits)
        return False

    from bumble.core import ProtocolError
    with pytest.raises(ProtocolError):
        await asyncio.wait_for(radio.pair(tile.address, refuse), 6)
    assert calls == [6] and settings.load_key(tile.address) is None


async def test_no_just_works_fallback(fixture, settings):
    from bumble import pairing
    from bumble.core import ProtocolError

    radio, tile = fixture
    tile.host.pairing_config_factory = lambda _: pairing.PairingConfig(
        sc=True, mitm=False, bonding=True, delegate=pairing.PairingDelegate(pairing.PairingDelegate.NO_OUTPUT_NO_INPUT))
    with pytest.raises(ProtocolError):
        await asyncio.wait_for(radio.pair(tile.address, tile.compare), 6)
    await until(lambda: not tile.host.connections)
    assert settings.load_key(tile.address) is None


async def test_pair_preflights_private_storage(fixture, settings):
    radio, tile = fixture
    settings.bonds.mkdir()
    settings.bonds.chmod(0o755)
    with pytest.raises(PermissionError):
        await radio.pair(tile.address, tile.compare)
    assert await tile.host.keystore.get(CENTRAL) is None
    assert settings.load_key(tile.address) is None


async def test_reopens_terminated_hci_transport(fixture, settings, monkeypatch):
    from bumble import controller, transport
    from bumble.transport.common import Transport

    from bhms.transport.ble import BleRadio

    _, tile = fixture
    opened = []

    async def virtual_hci(name):
        assert name == settings.hci
        hci = controller.Controller(CENTRAL, link=tile.bus)
        opened.append(hci)
        return Transport(hci, hci)

    monkeypatch.setattr(transport, "open_transport", virtual_hci)
    radio = BleRadio(settings)
    try:
        expected = {tile.address: settings.profiles[0].service}
        assert await radio.scan() == expected
        original, = opened
        tile.bus.remove_controller(original)
        original.terminated.set_result(None)
        original.host.on_transport_lost()
        assert await radio.scan() == expected
        assert len(opened) == 2
    finally:
        await radio.close()


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo-terminal")
async def test_serial_hci_pair_and_gateway_roundtrip(fixture, settings, tmp_path):
    """Send real H4 frames over a private terminal to the simulated central controller."""
    import fcntl
    from dataclasses import replace

    from bumble import controller
    from bumble.transport.common import PacketParser

    from bhms.transport.ble import BleRadio

    _, tile = fixture
    master, slave = os.openpty()
    loop = asyncio.get_running_loop()
    # Give the transport our own terminal without adding arbitrary paths to the TOML format.
    radio = BleRadio(replace(settings, hci=f"serial:{os.ttyname(slave)},115200", timeout_ms=2000))
    sent = []

    class Wire:
        def on_packet(self, packet):
            sent.append(packet[0])
            assert os.write(master, packet) == len(packet)

    hci = controller.Controller(CENTRAL, link=tile.bus, host_sink=Wire())
    parser = PacketParser(hci)
    loop.add_reader(master, lambda: parser.feed_data(os.read(master, 7)))
    try:
        (tmp_path / "usb-radio").symlink_to(os.ttyname(slave))
        ext = DiscoveryExtension(ble=radio, usb_serial_dir=tmp_path)
        assert ext.scan_usb_serial() == []
        fcntl.flock(slave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            await radio.scan()
        assert not sent
        fcntl.flock(slave, fcntl.LOCK_UN)
        await radio.pair(tile.address, tile.compare)
        with pytest.raises(BlockingIOError):
            fcntl.flock(slave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        await radio.close()
        fcntl.flock(slave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(slave, fcntl.LOCK_UN)
        async with gateway(tmp_path, radio) as (_, client):
            await mount(client)
            lease = (await client.leases_acquire([UID], 10000)).lease
            assert (await submit(client, 30, "over-serial", lease)).state == "completed"
            obs = (await client.properties_read(UID, "illuminance", fresh=True)).observation
            assert obs.value == 162 and tile.writes == [300]
            assert {2, 4} <= set(sent)  # ACL data and HCI events
    finally:
        await radio.close()
        loop.remove_reader(master)
        tile.bus.remove_controller(hci)
        os.close(master)
        os.close(slave)


def test_cli_pair_commission_and_read_from_remembered_grant(tmp_path, monkeypatch):
    pytest.importorskip("bumble")
    from bumble import controller, keys, link, transport
    from bumble.transport.common import Transport
    from typer.testing import CliRunner

    from bhms.cli.main import app
    from bhms.testing.ble import Tile

    config = tmp_path / "gateway.toml"
    (tmp_path / "tile.json").write_bytes(PROFILE.read_bytes())
    config.write_text(f'''[gateway]
state_dir = "state"
[discovery]
usb_serial_dir = "empty"
[discovery.ble]
hci = "usb:0"
address = "{CENTRAL}"
bonds = "bonds"
profiles = ["tile.json"]
scan_ms = 250
''')
    bonds = keys.MemoryKeyStore()
    tiles = []

    async def virtual_hci(name):
        assert name == "usb:0"
        bus = link.LocalLink()
        tile = Tile(bus, 0, 5, 12)
        tiles.append(tile)
        tile.host.keystore = bonds
        await tile.start()
        hci = controller.Controller(CENTRAL, link=bus)

        class Adapter(Transport):
            async def close(self):
                await tile.close()
                await super().close()

        return Adapter(hci, hci)

    monkeypatch.setattr(transport, "open_transport", virtual_hci)

    def cli(command, *args, answers=""):
        result = CliRunner().invoke(app, [command, str(config), *args], input=answers)
        assert result.exit_code == 0, (result.output, result.exception)
        return result

    before, = json.loads(cli("discover").stdout)["candidates"]
    assert not before["ble"]["paired"]
    paired = cli("ble-pair", before["ble"]["address"], answers="y\ny\n")
    number, digits = tiles[-1].pairing_display.get_nowait()
    assert digits == 6 and f"{number:06d}" in paired.output and "Bond saved" in paired.stdout
    after, = json.loads(cli("discover").stdout)["candidates"]
    assert after["ble"]["paired"]
    approved = cli("commission", after["candidateId"], "--as", "optics", "--fingerprint",
                   after["ble"]["bindingFingerprint"], "--remember", answers="y\n")
    # Some versions of Typer's CliRunner echo the simulated keypress to stdout.
    assert json.loads(approved.stdout.lstrip().removeprefix("y\n"))["commissioned"]
    reading = json.loads(cli("read", UID, "illuminance", "--fresh", "--json").stdout)
    assert reading["data"]["observation"]["value"] == 12
    assert tiles[-1].reads == 1 and not any(tile.writes for tile in tiles)


async def test_lost_peer_bond_requires_original_key_and_new_lease(fixture, tmp_path):
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    saved = await tile.host.keystore.get(CENTRAL)
    assert saved and saved.ltk
    async with gateway(tmp_path, radio) as (gw, client):
        await mount(client)
        upstream = gw.upstreams["optics"]
        lease = (await client.leases_acquire([UID], 30000)).lease
        await tile.host.keystore.delete(CENTRAL)
        connection, = tile.host.connections.values()
        await connection.disconnect()
        await until(lambda: "BLE bond" in upstream.cause)
        assert not upstream.available and upstream.connections == 1
        with pytest.raises(BhmsError):
            await submit(client, 20, "offline", lease)
        assert not tile.reads and not tile.writes
        await tile.host.keystore.update(CENTRAL, saved)
        await until(lambda: upstream.available)
        assert upstream.connections == 2
        with pytest.raises(BhmsError):
            await client.leases_renew(lease.lease_id, 10000)
        fresh = (await client.leases_acquire([UID], 30000)).lease
        assert (await submit(client, 15, "restored", fresh)).state == "completed"
        assert tile.writes == [150]


def test_scaled_wire_units_and_exact_encoding():
    spec = Scalar(encoding="i16le", minimum=-100, maximum=200, scale=0.01, unit="Cel")
    assert spec.pack(-1.25) == b"\x83\xff" and spec.unpack(b"\x83\xff") == -1.25
    for v in (0.005, float("inf"), float("nan"), 201):
        with pytest.raises(ValueError):
            spec.pack(v)
    for raw in (b"\x00", b"\xff\x7f", b"\x00\x00\x00"):
        with pytest.raises(ValueError):
            spec.unpack(raw)


def test_bonds_private_and_never_silently_replaced(settings):
    peer = "EA:BB:CC:DD:EE:FF"
    settings.save(peer, b"x" * 16)
    binding = BleBinding.select(settings, peer, settings.profiles[0])
    assert binding.fingerprint and binding.verified_key() == b"x" * 16
    assert (b"x" * 16).hex() not in repr(binding)
    with pytest.raises(FileExistsError):
        settings.save(peer, b"y" * 16)
    settings.bonds.chmod(0o755)
    with pytest.raises(BhmsError):
        binding.verified_key()


@pytest.mark.parametrize("changes", [
    {"hci": "tcp-client:localhost:9000"}, {"hci": "usb:0", "pair": True}, {"scan_ms": True},
    {"profiles": []}, {"profiles": [str(PROFILE), str(PROFILE)]}, {"address": "00:11:22:33:44:55"},
    {"address": CENTRAL + "/P"}, {"profiles": [False]}, {"timeout_ms": 9999999},
])
def test_invalid_local_radio_settings(tmp_path, changes):
    raw = dict(hci="usb:0", address=CENTRAL, bonds="bonds", profiles=[str(PROFILE)])
    with pytest.raises(ConfigError):
        DiscoveryConfig.from_dict({"ble": {**raw, **changes}}, tmp_path)


async def test_scan_drift_stale_approval_and_expiry(tmp_path, settings, monkeypatch):
    from bhms.transport.ble import BleRadio

    peer = "F0:00:00:00:02:03"
    settings.save(peer, b"x" * 16)
    radio = BleRadio(settings)
    # A controller may classify a reserved all-ones address as static random.
    # It must never spoil discovery of other advertisements.
    replies = {"FF:FF:FF:FF:FF:FF": settings.profiles[0].service, peer: settings.profiles[0].service}

    async def scan_local():
        return replies

    monkeypatch.setattr(radio, "scan", scan_local)
    async with gateway(tmp_path, radio) as (gw, client):
        now = 100.0
        gw.discovery._clock = lambda: now
        row = await scan(client)
        args = await prompt(client, row)
        old = settings.bond_path(peer).read_bytes()
        settings.bond_path(peer).unlink()
        settings.save(peer, b"y" * 16)
        assert row["ble"]["bindingFingerprint"] != (await scan(client))["ble"]["bindingFingerprint"]
        settings.bond_path(peer).write_bytes(old)
        await scan(client)
        with pytest.raises(BhmsError) as rejected:
            await client.request(COMMISSION, args)
        assert rejected.value.bhms_code == "PRECONDITION_FAILED"
        now += 31
        assert not (await client.request(LIST, {}))["candidates"]
        await scan(client)
        replies.clear()
        assert not (await client.request(SCAN, {}))["candidates"] and not gw.upstreams


async def test_unavailable_radio_does_not_hide_other_sources(tmp_path, settings, monkeypatch):
    from bhms.extensions.discovery import DiscoveryBus
    from bhms.transport.ble import BleRadio

    radio = BleRadio(settings)

    async def unplugged():
        raise OSError("local adapter removed")

    monkeypatch.setattr(radio, "scan", unplugged)
    bus = DiscoveryBus()
    gw = Gateway(GatewayConfig(state_dir=tmp_path / "gateway"))
    DiscoveryExtension(bus=bus, ble=radio, usb_serial_dir=tmp_path / "empty").attach(gw)
    async with gw, await Client.from_transport(await connect_in_process(gw.rpc)) as client:
        with pytest.raises(BhmsError) as denied:
            await client.request(SCAN, {})
        assert denied.value.bhms_code == "DEVICE_UNAVAILABLE"
        bus.advertise("microscope")
        report = (await AgentBridge(client, discovery_tool=True).call("bhms_candidates", {"scan": True})).data
        assert report["unavailableSources"] == ["ble"]
        assert [c["candidateId"] for c in report["candidates"]] == ["microscope"]


async def test_gatt_layout_mismatch_blocks_admission(fixture, settings, tmp_path):
    from dataclasses import replace
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    profile, = settings.profiles
    wrong = profile.actions[0].model_copy(update={"uuid": profile.properties[0].uuid})  # read-only
    radio.settings = replace(settings, profiles=(profile.model_copy(update={"actions": (wrong,)}),))
    async with gateway(tmp_path, radio) as (gw, client):
        with pytest.raises(BhmsError) as denied:
            await mount(client)
        assert denied.value.bhms_code == "DEVICE_UNAVAILABLE"
        assert not tile.reads and not tile.writes and not gw.upstreams


async def test_cached_characteristic_without_age_bound_never_satisfies_max_age(fixture, settings, tmp_path):
    from dataclasses import replace
    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    profile, = settings.profiles
    stale = profile.properties[0].model_copy(update={"max_sample_age_ms": None})
    changed = profile.model_copy(update={"properties": (stale,) + profile.properties[1:]})
    radio.settings = replace(settings, profiles=(changed,))
    async with gateway(tmp_path, radio) as (_, client):
        await mount(client)
        obs = (await client.properties_read(UID, "illuminance", fresh=True)).observation
        assert obs.value == 12 and obs.age_ms is None
        with pytest.raises(BhmsError) as denied:
            await client.properties_read(UID, "illuminance", fresh=True, max_age_ms=500)
        assert denied.value.bhms_code == "STALE"


async def test_transaction_requires_lease_and_scope_before_read(fixture, settings, tmp_path):
    from dataclasses import replace

    from bhms.runtime.authority import token_digest

    radio, tile = fixture
    await radio.pair(tile.address, tile.compare)
    profile, = settings.profiles
    consuming = profile.properties[0].model_copy(update={"passive": False})
    changed = profile.model_copy(update={"properties": (consuming,) + profile.properties[1:]})
    radio.settings = replace(settings, profiles=(changed,))
    principals = {
        "observer": {"tokens": [token_digest("reader")], "scopes": ["read", "lease"]},
        "sampler": {"tokens": [token_digest("tester")], "scopes": [
            "read", "lease", f"invoke:{UID}/illuminance", f"invoke:{UID}/set_level"],
            "bounds": {f"{UID}/set_level": {"value": {"maximum": 25}}}},
    }
    async with gateway(tmp_path, radio, principals=principals) as (gw, admin):
        await mount(admin)
        listener = await gw.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        async with await Client.connect(url, token="reader") as reader:
            lease = (await reader.leases_acquire([UID], 10000)).lease
            with pytest.raises(BhmsError) as denied:
                await reader.properties_read(UID, "illuminance", fresh=True, lease_id=lease.lease_id)
            assert denied.value.bhms_code == "UNAUTHORIZED" and tile.reads == 0
            await reader.leases_release(lease.lease_id)
        async with await Client.connect(url, token="tester") as agent:
            with pytest.raises(BhmsError):
                await agent.properties_read(UID, "illuminance", fresh=True)
            assert tile.reads == 0
            lease = (await agent.leases_acquire([UID], 10000)).lease
            with pytest.raises(BhmsError):
                await submit(agent, 25.1, "too-high", lease)
            assert not tile.writes
            assert (await submit(agent, 25, "in-bounds", lease)).state == "completed"
            result = await agent.properties_read(UID, "illuminance", fresh=True, lease_id=lease.lease_id)
            assert result.observation.value == 137 and tile.reads == 1 and tile.writes == [250]
            await agent.leases_release(lease.lease_id)
            # A replay of this local server's startup epoch cannot discard a
            # consuming read. A replacement really does invalidate the sample.
            up = gw.upstreams["optics"]
            epoch = up.cfg.connector.server.observations.epoch
            gw._ingest(up, {"type": "device.epoch", "deviceId": "tile", "data": {"epoch": epoch}})
            assert (await agent.properties_read(UID, "illuminance")).observation.value == 137
            gw._ingest(up, {"type": "device.replaced", "deviceId": "tile", "data": {"epoch": epoch}})
            with pytest.raises(BhmsError):
                await agent.properties_read(UID, "illuminance")
            assert tile.reads == 1
